---
title: "Khách bị trừ tiền nhưng không có đơn hàng: transaction xuyên 2 service"
number: 34
read_time: 12
frequency: 4
level: Mid–Senior
description: "Vì sao `@Transactional` không cứu được khi gọi sang service khác, vì sao không dùng 2PC, và cách làm Saga + Outbox + consumer idempotent."
tags:
  - microservices
  - saga
  - outbox
  - kafka
  - transaction
---

# Bài 34: Khách bị trừ tiền nhưng không có đơn hàng, transaction xuyên 2 service

> **Phần 7: Bài toán thực tế ở dự án** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring Data JPA, PostgreSQL, Kafka (Spring for Apache Kafka)
>
> **Sau bài này bạn trả lời được:** Làm sao đảm bảo dữ liệu nhất quán khi một nghiệp vụ đi qua 2 service? Vì sao không dùng 2PC? Saga và Outbox pattern là gì, dùng thế nào?

---

## 1. Bối cảnh

Hệ thống vừa tách monolith thành 2 service, mỗi service có database riêng:

- **Order service**, dùng `order_db`
- **Payment service**, dùng `payment_db`, quản lý ví và giao dịch

Code đặt hàng bên Order service viết theo kiểu quen thuộc:

```java
@Service
@RequiredArgsConstructor
public class OrderService {

    private final OrderRepository orderRepo;
    private final PaymentClient paymentClient;   // gọi REST sang Payment service

    @Transactional
    public Order placeOrder(PlaceOrderRequest req) {
        Order order = orderRepo.save(Order.pending(req.userId(), req.items()));

        paymentClient.charge(new ChargeRequest(order.getId(), req.userId(), order.getTotal()));

        order.confirm();
        return order;
    }
}
```

Nhìn qua thì có vẻ ổn: lỗi gì thì `@Transactional` rollback. Hai tuần sau thì có ticket:

> "Tài khoản của tôi **bị trừ 1.250.000đ** nhưng app báo đặt hàng thất bại, vào lịch sử cũng **không có đơn**."

Kiểm tra log của Order service:

```
ERROR c.s.order.OrderService - placeOrder failed
org.springframework.web.client.ResourceAccessException: I/O error on POST request for
"http://payment-service/api/payments/charge": Read timed out
```

Kiểm tra từng database:

| Database | Dữ liệu |
|---|---|
| `payment_db` | Có giao dịch `SUCCESS` cho đơn `98123`, ví bị trừ tiền |
| `order_db` | **Không có** đơn `98123`, vì đã rollback |

Tức là tiền đã bị trừ, còn đơn hàng thì biến mất.

---

## 2. Vì sao xảy ra

`@Transactional` chỉ quản lý **một connection tới một database**. Lời gọi HTTP sang service khác nằm hoàn toàn ngoài transaction đó.

```
Order Service                                  Payment Service
─────────────                                  ───────────────
BEGIN (order_db)
INSERT order 98123
   │
   ├── POST /charge ─────────────────────────►  BEGIN (payment_db)
   │                                            UPDATE wallet  (-1.250.000)
   │                                            INSERT payment SUCCESS
   │                                            COMMIT   ✓ tiền đã bị trừ thật
   │
   │   ◄────────── response chậm, timeout ───x
   │
ROLLBACK  ✗ đơn biến mất, còn Payment không hề biết
```

Ở đây có 2 vấn đề gốc:

**1. Một lời gọi qua mạng có 3 kết quả, không phải 2.** Ngoài *thành công* và *thất bại* còn có *không biết*: timeout, mất kết nối, service kia crash giữa chừng. Code ở trên coi "không biết" là "thất bại", rồi rollback dựa trên một giả định sai.

**2. Ghi vào 2 nơi không thể nguyên tử (dual write).** Kể cả khi đổi REST thành gửi message, đoạn code `save()` rồi `kafkaTemplate.send()` vẫn hỏng:

| Thứ tự | Lỗi xảy ra | Hậu quả |
|---|---|---|
| Gửi Kafka trước, commit DB sau | Commit DB lỗi | Có event của một đơn hàng **không tồn tại** |
| Commit DB trước, gửi Kafka sau | Service crash ngay sau commit | Đơn tồn tại nhưng **không ai biết** để trừ tiền |

> **Quy tắc: không có transaction nào bao được 2 database qua mạng. Phải thiết kế để mỗi bước là một local transaction, các bước nối với nhau bằng message đáng tin cậy, và bước nào lỗi thì có hành động bù trừ.**

---

## 3. Các cách làm

### Cách 0: Two-Phase Commit (2PC / XA). Vì sao gần như không ai dùng?

2PC có một coordinator hỏi tất cả các bên "chuẩn bị xong chưa?" rồi mới ra lệnh "commit". Về lý thuyết thì nó cho transaction phân tán thật. Thực tế thì không ai dùng, vì:

- **Lock trong lúc chờ:** mọi bên giữ lock cho đến khi coordinator quyết định. Coordinator chết thì các bên bị treo.
- **Không hỗ trợ REST và Kafka:** XA chỉ chạy giữa các resource hỗ trợ XA (một số database, JMS). Hai service nói chuyện qua HTTP thì không có XA.
- **Chậm:** thêm nhiều vòng gọi mạng cho mỗi transaction.

Trong phỏng vấn chỉ cần nêu được 3 ý trên là đủ, rồi chuyển sang Saga.

### Cách 1: Saga, chia nhỏ thành các local transaction và có bù trừ

Saga chia nghiệp vụ lớn thành **chuỗi local transaction**. Mỗi bước commit ngay trong database của nó. Nếu một bước sau thất bại thì chạy **hành động bù trừ (compensation)** cho các bước đã xong.

| Bước | Service | Hành động | Bù trừ nếu bước sau lỗi |
|---|---|---|---|
| 1 | Order | Tạo đơn `PENDING` | Hủy đơn (`CANCELLED`) |
| 2 | Payment | Trừ tiền | Hoàn tiền (refund) |
| 3 | Inventory | Giữ hàng | Trả hàng về kho |
| 4 | Order | Chuyển đơn sang `CONFIRMED` | — |

Ví dụ bước 3 hết hàng: Inventory báo lỗi → Payment hoàn tiền → Order hủy đơn. Saga **không rollback**, mà chạy thêm các bước để quay về trạng thái hợp lệ.

Có 2 cách điều phối:

```
Choreography (mỗi service tự nghe event rồi phản ứng)

  Order ──OrderCreated──► Payment ──PaymentCompleted──► Inventory ──StockReserved──► Order
    ▲                        │                              │
    └────PaymentFailed───────┘                              │
    ▲                                                       │
    └───────────── StockFailed (Payment nghe → refund) ─────┘


Orchestration (một "nhạc trưởng" ra lệnh từng bước)

                    ┌──────────► Payment: charge / refund
  OrderSaga ────────┼──────────► Inventory: reserve / release
  (state machine)   └──────────► Order: confirm / cancel
```

### Cách 2: Outbox pattern, để event không bao giờ bị mất

Saga cần message đáng tin cậy, nghĩa là phải xử lý được vấn đề dual write ở mục 2. Outbox giải quyết bằng cách **không gửi Kafka trong code nghiệp vụ**:

```
BEGIN (order_db)
  INSERT INTO orders ...                         ┐  cùng 1 local transaction
  INSERT INTO outbox_event (OrderCreated) ...    ┘  → cả 2 cùng commit hoặc cùng rollback
COMMIT

Outbox Relay (chạy riêng): đọc outbox chưa gửi ──► Kafka ──► đánh dấu đã gửi
```

Đơn hàng và event được ghi **nguyên tử** trong một database. Relay gửi theo kiểu **at-least-once**: có thể gửi trùng nhưng không bao giờ mất. Vì vậy bên nhận **bắt buộc phải idempotent**.

Relay có 2 cách làm:

- **Polling:** `@Scheduled` quét bảng outbox. Đơn giản, đủ dùng cho đa số hệ thống.
- **CDC (Debezium):** đọc WAL của PostgreSQL rồi đẩy sang Kafka. Độ trễ thấp, không phải quét bảng, nhưng tốn công vận hành Kafka Connect.

### Cách 3: Xử lý trạng thái "không biết"

Khi gặp timeout, **đừng kết luận là thất bại**. Hãy để đơn ở `PENDING` và kiểm tra lại:

- Gọi API tra cứu: `GET /payments?orderId=98123`
- Hoặc chạy **job đối soát** định kỳ: đơn `PENDING` quá 15 phút thì hỏi Payment, rồi confirm hoặc cancel theo kết quả thực tế.

Muốn hỏi lại an toàn thì `charge` phải **idempotent theo `orderId`**. Gọi lại lần 2 chỉ trả kết quả cũ, không trừ tiền thêm (xem bài 22).

### So sánh các cách làm

| Cách làm | Ưu điểm | Nhược điểm | Khi nào chọn |
|---|---|---|---|
| REST đồng bộ trong `@Transactional` (code ban đầu) | Viết nhanh, dễ hiểu | Sai dữ liệu khi timeout hoặc crash. **Không dùng được** cho tiền | Không nên dùng cho nghiệp vụ quan trọng |
| REST đồng bộ + tự gọi refund trong `catch` | Không cần Kafka | Crash giữa chừng thì không ai refund. Timeout vẫn không biết có nên refund hay không | Tạm thời, khi chưa có hạ tầng message |
| 2PC / XA | Nhất quán mạnh | Lock lâu, coordinator là điểm chết, không chạy được qua REST/Kafka | Hầu như không dùng trong microservices |
| **Saga choreography + Outbox** | Service độc lập, không có điểm chết tập trung | Flow nằm rải rác, khó theo dõi khi có trên 4 bước | 2–4 bước, ít nhánh rẽ |
| **Saga orchestration + Outbox** | Flow nằm ở một chỗ, dễ đọc, dễ thêm bước | Thêm một thành phần phải vận hành | Nhiều bước, nhiều nhánh, cần theo dõi trạng thái từng saga |
| Workflow engine (Temporal, Camunda) | Có sẵn retry, timeout, lịch sử, UI theo dõi | Học và vận hành tốn công | Có nhiều quy trình dài, phức tạp |

---

## 4. Code sau khi sửa

Ví dụ dùng **choreography + Outbox** cho 2 service: Order và Payment.

### Order service: tạo đơn và ghi event trong cùng transaction

```java
public enum OrderStatus { PENDING, CONFIRMED, CANCELLED }

@Entity
@Table(name = "outbox_event")
@Getter @NoArgsConstructor
public class OutboxEvent {
    @Id private UUID id;
    private String aggregateId;          // orderId, dùng làm Kafka key để giữ thứ tự theo đơn
    private String type;                 // "OrderCreated"
    @JdbcTypeCode(SqlTypes.JSON)
    private String payload;
    private Instant createdAt;
    private Instant publishedAt;         // null = chưa gửi

    public static OutboxEvent of(String aggregateId, String type, String payload) { ... }
    public void markPublished() { this.publishedAt = Instant.now(); }
}
```

```java
public record OrderCreated(long orderId, long userId, BigDecimal amount) {}

@Service
@RequiredArgsConstructor
public class OrderService {

    private final OrderRepository orderRepo;
    private final OutboxRepository outboxRepo;
    private final ObjectMapper json;

    @Transactional
    public Order placeOrder(PlaceOrderRequest req) {
        Order order = orderRepo.save(Order.pending(req.userId(), req.items()));

        var event = new OrderCreated(order.getId(), req.userId(), order.getTotal());
        outboxRepo.save(OutboxEvent.of(String.valueOf(order.getId()), "OrderCreated", toJson(event)));

        return order;   // ✓ trả về PENDING, client hiển thị "Đang xử lý thanh toán"
    }

    private String toJson(Object value) {
        try {
            return json.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException(e);   // ✓ đổi sang unchecked để chắc chắn rollback
        }
    }
}
```

> Vì sao phải có `toJson()`? `writeValueAsString()` ném `JsonProcessingException`, là **checked exception**. Nếu để nó thoát ra khỏi method thì `@Transactional` sẽ **commit** (bẫy 2 của bài 08): đơn được lưu nhưng không có event, và saga bị kẹt ngay từ bước đầu.

API trả về `202 Accepted` với trạng thái `PENDING`. App hỏi lại trạng thái theo chu kỳ hoặc nhận push khi đơn chuyển trạng thái.

### Outbox relay: gửi event an toàn khi chạy nhiều instance

```java
public interface OutboxRepository extends JpaRepository<OutboxEvent, UUID> {

    @Query(value = """
        SELECT * FROM outbox_event
        WHERE published_at IS NULL
        ORDER BY created_at
        LIMIT :limit
        FOR UPDATE SKIP LOCKED
        """, nativeQuery = true)
    List<OutboxEvent> lockUnpublished(int limit);
}

@Component
@RequiredArgsConstructor
@Slf4j
public class OutboxRelay {

    private final OutboxRepository outboxRepo;
    private final KafkaTemplate<String, String> kafka;

    @Scheduled(fixedDelay = 500)
    @Transactional
    public void publish() {
        for (OutboxEvent e : outboxRepo.lockUnpublished(100)) {
            try {
                kafka.send("order-events", e.getAggregateId(), e.getPayload()).get(5, TimeUnit.SECONDS);
                e.markPublished();
            } catch (Exception ex) {
                log.warn("Gửi outbox {} thất bại, lần chạy sau sẽ thử lại", e.getId(), ex);
                return;   // dừng batch để giữ thứ tự, lần sau gửi tiếp
            }
        }
    }
}
```

- `FOR UPDATE SKIP LOCKED`: khi chạy 3 instance, mỗi instance lấy một nhóm bản ghi khác nhau, không gửi trùng nhau và không phải chờ lock của nhau.
- `.get()`: chờ Kafka xác nhận đã nhận rồi mới đánh dấu là đã gửi. Nếu crash ngay sau khi gửi mà chưa kịp đánh dấu, lần sau event sẽ bị gửi lại, và **đây là lý do bên nhận phải idempotent**.
- Type header và chọn topic theo `type`: lược bỏ cho gọn.

### Payment service: idempotent consumer

```java
@Component
@RequiredArgsConstructor
public class OrderEventListener {

    private final PaymentRepository paymentRepo;
    private final WalletRepository walletRepo;
    private final OutboxRepository outboxRepo;
    private final ObjectMapper json;

    @KafkaListener(topics = "order-events", groupId = "payment-service")
    @Transactional
    public void onOrderCreated(String message) {
        var event = fromJson(message, OrderCreated.class);   // helper tương tự toJson() ở trên

        if (paymentRepo.existsByOrderId(event.orderId())) {
            return;   // ✓ đã xử lý rồi (message trùng) → bỏ qua
        }

        Wallet wallet = walletRepo.findByUserIdForUpdate(event.userId()).orElseThrow();
        PaymentEvent result;
        if (wallet.canWithdraw(event.amount())) {
            wallet.withdraw(event.amount());
            paymentRepo.save(Payment.success(event.orderId(), event.amount()));
            result = new PaymentCompleted(event.orderId());
        } else {
            paymentRepo.save(Payment.failed(event.orderId(), "INSUFFICIENT_BALANCE"));
            result = new PaymentFailed(event.orderId(), "INSUFFICIENT_BALANCE");
        }

        outboxRepo.save(OutboxEvent.of(
            String.valueOf(event.orderId()), result.getClass().getSimpleName(), toJson(result)));
    }
}
```

```sql
-- Chốt chặn cuối ở tầng DB: kể cả 2 message trùng được xử lý song song thì cũng chỉ 1 bản ghi thắng
ALTER TABLE payment ADD CONSTRAINT uq_payment_order UNIQUE (order_id);
```

> Không đủ tiền là **kết quả nghiệp vụ**, không phải exception. Ở đây ta lưu lại bản ghi `FAILED` và gửi event báo thất bại, transaction vẫn commit bình thường. Nhờ vậy không dính bẫy "nuốt exception" ở bài 08: không có gì cần rollback cả.

### Order service: nhận kết quả, chỉ chuyển trạng thái từ PENDING

```java
public sealed interface PaymentEvent permits PaymentCompleted, PaymentFailed {
    long orderId();   // record tự sinh accessor orderId() nên không cần viết thêm gì
}
public record PaymentCompleted(long orderId) implements PaymentEvent {}
public record PaymentFailed(long orderId, String reason) implements PaymentEvent {}

@KafkaListener(topics = "payment-events", groupId = "order-service")
@Transactional
public void onPaymentEvent(ConsumerRecord<String, String> record) {
    PaymentEvent event = parse(record);   // đọc type từ header → class tương ứng
    Order order = orderRepo.findById(event.orderId()).orElseThrow();

    if (order.getStatus() != OrderStatus.PENDING) {
        return;   // ✓ đã xử lý rồi → idempotent
    }

    switch (event) {
        case PaymentCompleted c -> order.confirm();
        case PaymentFailed f    -> order.cancel(f.reason());
    }
}
```

`sealed` + switch pattern matching (Java 21): thêm loại event mới mà quên xử lý thì **compiler báo lỗi** ngay.

### Kiểm chứng: thử phá hệ thống, đừng chỉ test happy case

| Kịch bản | Cách giả lập | Kết quả mong đợi |
|---|---|---|
| Payment service chết 5 phút | `docker stop payment` | Đơn ở `PENDING`, Payment chạy lại thì đơn → `CONFIRMED` |
| Event bị gửi trùng | Gửi lại tay một message `OrderCreated` | Chỉ có 1 bản ghi payment, ví chỉ bị trừ 1 lần |
| Không đủ tiền | User có ví 0đ | Đơn → `CANCELLED`, ví không đổi |
| Order service crash sau khi commit, trước khi relay gửi | `kill -9` ngay sau khi tạo đơn | Event vẫn nằm trong outbox, khởi động lại thì được gửi |

Ở môi trường thật, thêm 2 cảnh báo để phát hiện saga bị kẹt:

```sql
-- Outbox gửi chậm: relay chết hoặc Kafka có vấn đề
SELECT count(*) FROM outbox_event
WHERE published_at IS NULL AND created_at < now() - interval '1 minute';

-- Saga bị kẹt: đơn PENDING quá lâu → job đối soát xử lý, hoặc báo người kiểm tra
SELECT id FROM orders
WHERE status = 'PENDING' AND created_at < now() - interval '15 minutes';
```

Integration test các kịch bản trên chạy với Kafka và PostgreSQL thật bằng Testcontainers (bài 60).

---

## Câu chuyện STAR mẫu

> Thay bằng số liệu và bối cảnh dự án của bạn.

- **Situation:** Sau khi tách Payment ra service riêng, mỗi tuần có khoảng 3–5 ca khách bị trừ tiền mà không có đơn. CS phải hoàn tiền thủ công.
- **Task:** Em được giao đảm bảo không còn sai lệch giữa đơn hàng và thanh toán, mà không làm chậm luồng đặt hàng.
- **Action:** Em phân tích log và thấy nguyên nhân là timeout khi gọi REST nằm trong `@Transactional`. Em chuyển sang Saga choreography với Outbox pattern, làm cho consumer bên Payment idempotent bằng unique constraint trên `order_id`, và thêm job đối soát cho các đơn `PENDING` quá 15 phút.
- **Result:** Sau 2 tháng không còn ca sai lệch nào cần xử lý thủ công. API đặt hàng trả về nhanh hơn vì không còn phải chờ Payment. Job đối soát tự xử lý vài ca timeout mỗi tuần.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Một nghiệp vụ đi qua 2 service, làm sao đảm bảo dữ liệu nhất quán?"*

> "Em không dùng 2PC, vì nó giữ lock lâu, coordinator chết là cả hệ thống treo, và nó không chạy được qua REST hay Kafka. Em dùng Saga: chia nghiệp vụ thành các local transaction, mỗi bước có một hành động bù trừ. Ví dụ đặt hàng thì Order tạo đơn PENDING, Payment trừ tiền, bước sau lỗi thì Payment hoàn tiền và Order hủy đơn.
>
> Để event giữa các bước không bị mất, em dùng Outbox pattern: ghi event vào bảng outbox trong cùng transaction với dữ liệu nghiệp vụ, rồi có relay đẩy sang Kafka. Relay gửi theo kiểu at-least-once nên consumer phải idempotent, em chặn bằng unique key theo orderId.
>
> Ngoài ra, khi gọi sang service khác bị timeout thì em không coi là thất bại, mà để trạng thái PENDING rồi đối soát lại. Dự án trước của em từng bị trừ tiền mà mất đơn đúng vì lỗi này, sau khi chuyển sang Saga + Outbox thì không còn ca nào phải xử lý thủ công."

---

## 6. Câu hỏi đào sâu

**"Saga không có isolation. Trong lúc saga chạy, người khác đọc được dữ liệu dở dang thì sao?"**

> Đúng, đây là điểm yếu của Saga: không có chữ I trong ACID. Cách xử lý thường dùng là **semantic lock**: đánh dấu bằng trạng thái. Đơn `PENDING` thì UI hiển thị "Đang xử lý", kho không được xuất hàng, khách không được hủy. Business logic phải tôn trọng các trạng thái trung gian này.

**"Hành động bù trừ cũng thất bại thì sao?"**

> Bù trừ phải được thiết kế để **luôn thành công về mặt nghiệp vụ** và idempotent. Ví dụ refund thì không bao giờ được từ chối vì lý do nghiệp vụ. Lỗi kỹ thuật thì retry có backoff. Retry hết số lần mà vẫn lỗi thì đẩy vào dead letter queue và báo động cho người xử lý. Không được im lặng bỏ qua.

**"Sao không dùng `@TransactionalEventListener(phase = AFTER_COMMIT)` để gửi Kafka sau khi commit cho đơn giản?"**

> Vì nó vẫn là dual write. Service crash hoặc Kafka lỗi ngay sau commit thì event mất vĩnh viễn, không có gì để thử lại. Outbox lưu event vào database nên sống sót qua crash, relay sẽ gửi lại.

**"Choreography và orchestration chọn cái nào?"**

> Flow ngắn khoảng 2–3 bước, ít nhánh thì chọn choreography: đơn giản, không cần thêm thành phần. Flow dài, nhiều nhánh, cần biết một saga đang ở bước nào thì chọn orchestration, vì logic nằm ở một chỗ và dễ debug. Choreography mà quá nhiều bước thì event bắn qua lại khắp nơi, không ai nắm được toàn bộ flow.

---

## 7. Ghi nhớ nhanh

- `@Transactional` chỉ bao **một database**. Gọi HTTP sang service khác nằm ngoài transaction.
- Gọi qua mạng có 3 kết quả: thành công, thất bại, **không biết**. Timeout thì để `PENDING` rồi đối soát, đừng tự rollback.
- **2PC:** lock lâu, coordinator là điểm chết, không chạy qua REST/Kafka. **Saga:** chuỗi local transaction + bù trừ.
- **Outbox:** ghi event cùng transaction với dữ liệu, relay gửi at-least-once, nên **consumer phải idempotent** (unique key).
- Saga không có isolation: dùng trạng thái trung gian (semantic lock). Bù trừ phải idempotent và không được thất bại về nghiệp vụ.
