---
title: "Kafka rebalance xong, kho bị trừ 2 lần và đơn đã giao quay về Đang giao"
number: 38
read_time: 12
frequency: 5
level: Mid–Senior
description: "Vì sao Kafka giao message ít nhất một lần, vì sao rebalance làm xử lý lại cả batch, vì sao thiếu key thì mất thứ tự. Cách làm consumer idempotent, bỏ qua event cũ bằng version, cấu hình retry và dead letter topic."
tags:
  - kafka
  - idempotency
  - microservices
  - spring
---

# Bài 38: Kafka rebalance xong, kho bị trừ 2 lần và đơn đã giao quay về "Đang giao"

> **Phần 7: Bài toán thực tế ở dự án** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring for Apache Kafka 3.x, PostgreSQL
>
> **Sau bài này bạn trả lời được:** Vì sao Kafka consumer nhận trùng message? Kafka đảm bảo thứ tự đến mức nào? Làm consumer idempotent, retry và dead letter topic thế nào cho đúng?

---

## 1. Bối cảnh

`inventory-service` nghe topic `order-events` để làm 2 việc: trừ tồn kho khi đơn được xác nhận, và cập nhật trạng thái đơn để kho theo dõi việc giao hàng.

```java
@KafkaListener(topics = "order-events", groupId = "inventory-service", concurrency = "3")
@Transactional
public void on(OrderEvent event) {
    switch (event) {
        case OrderConfirmed e -> {
            stockService.decrease(e.items());
            warehouseClient.reserve(e.orderId(), e.items());     // gọi API kho, khoảng 800ms
        }
        case OrderShipped e   -> trackingRepo.updateStatus(e.orderId(), TrackingStatus.SHIPPED);
        case OrderDelivered e -> trackingRepo.updateStatus(e.orderId(), TrackingStatus.DELIVERED);
    }
}
```

Bên `order-service` gửi event như sau:

```java
kafkaTemplate.send("order-events", event);       // không truyền key
```

Hôm flash sale, số đơn tăng gấp khoảng 8 lần. Có 2 ticket:

> Kho: "Tồn kho trên hệ thống thấp hơn thực tế khoảng **400 sản phẩm**, kiểm kê không thấy mất hàng."
>
> CSKH: "Có đơn khách đã nhận hàng, nhưng màn hình theo dõi lại hiện **Đang giao**."

Log của consumer lúc cao điểm:

```
WARN  o.a.k.c.c.i.ConsumerCoordinator : [Consumer clientId=consumer-inventory-service-2, groupId=inventory-service]
      consumer poll timeout has expired. This means the time between subsequent calls to poll() was longer than
      the configured max.poll.interval.ms, which typically implies that the poll loop is spending too much time
      processing messages. ...
ERROR o.s.k.l.KafkaMessageListenerContainer : Consumer exception
      org.apache.kafka.clients.consumer.CommitFailedException: Commit cannot be completed since the group has
      already rebalanced and assigned the partitions to another member. ...
```

---

## 2. Vì sao xảy ra

### Trừ kho 2 lần: Kafka giao message "ít nhất một lần"

Consumer xử lý theo vòng lặp: `poll()` lấy về một lô message, xử lý từng cái, rồi **commit offset** để báo "tôi đã xử lý đến đây". Với Spring Kafka, mặc định (`AckMode.BATCH`) offset được commit sau khi xử lý xong **cả lô** của một lần `poll()`.

Mặc định mỗi lần `poll()` trả về tối đa 500 message (`max.poll.records`). Mỗi message gọi API kho khoảng 800ms, nên một lô mất khoảng 400 giây. Con số này vượt `max.poll.interval.ms` (mặc định 5 phút), nên Kafka coi consumer đã chết:

```
Consumer A: poll() → 500 message → xử lý... (đã trừ kho cho 380 đơn)
                                      │
            5 phút chưa gọi poll() lần nữa → Kafka đá A ra khỏi group, REBALANCE
                                      │
Consumer B: nhận partition của A, đọc từ offset ĐÃ COMMIT cuối cùng
            → xử lý lại từ đầu cả 500 message → 380 đơn bị trừ kho LẦN 2
Consumer A: xử lý xong, commit → CommitFailedException (partition không còn là của A)
```

Rebalance chỉ là một nguồn gây trùng. Message cũng bị giao lại khi consumer crash trước lúc commit, khi deploy (pod tắt giữa lô), hoặc khi chính phía gửi gửi lại (relay outbox ở bài 34 là ví dụ). Kafka chỉ đảm bảo **at-least-once**: không mất, nhưng có thể trùng.

### Đơn "Đang giao" sau khi đã giao: thứ tự chỉ được đảm bảo trong một partition

Kafka chỉ đảm bảo thứ tự **trong cùng một partition**. Message có key thì đi vào partition theo `hash(key) % số partition`, nên các message cùng key luôn vào cùng một partition. Message không có key thì được rải ra các partition. Ở đây `OrderShipped` và `OrderDelivered` của cùng một đơn rơi vào 2 partition khác nhau, do 2 thread khác nhau xử lý:

```
order-service gửi:   OrderShipped(#981)  ──► partition 2 ──► thread 2 (đang kẹt sau lô dài)
                     OrderDelivered(#981) ──► partition 5 ──► thread 3 (rảnh)

inventory xử lý:     DELIVERED (thread 3) ... rồi mới SHIPPED (thread 2)  → ghi đè, quay về "Đang giao"
```

Quy tắc rút ra: **Kafka giao ít nhất một lần, và chỉ giữ thứ tự trong một partition. Consumer nào cũng phải idempotent, event của cùng một thực thể phải có cùng key, và consumer phải tự bỏ qua event cũ hơn dữ liệu đang có.**

---

## 3. Các cách làm

### Cách 1: Consumer idempotent bằng bảng `processed_event`

Mỗi event mang một `eventId` duy nhất do phía gửi sinh ra. Consumer ghi `eventId` vào một bảng **trong cùng transaction** với việc nghiệp vụ. Event trùng thì không ghi được, và mình bỏ qua:

```sql
CREATE TABLE processed_event (
    consumer_group VARCHAR(100) NOT NULL,
    event_id       UUID         NOT NULL,
    processed_at   TIMESTAMPTZ  NOT NULL DEFAULT now(),
    PRIMARY KEY (consumer_group, event_id)
);
```

```java
@Modifying
@Query(value = """
        INSERT INTO processed_event (consumer_group, event_id)
        VALUES (:group, :eventId)
        ON CONFLICT DO NOTHING
        """, nativeQuery = true)
int markProcessed(String group, UUID eventId);    // 1: lần đầu thấy, 0: đã xử lý rồi
```

Vì cùng transaction nên chỉ có 2 khả năng: hoặc cả việc trừ kho lẫn bản ghi `processed_event` cùng được commit, hoặc cả hai cùng rollback. Hai consumer cùng xử lý một event song song thì câu `INSERT` sau phải chờ câu trước commit, rồi trả về 0.

Bài 34 dùng cách khác: idempotent tự nhiên nhờ unique constraint trên dữ liệu nghiệp vụ (`payment.order_id`). Có khóa tự nhiên như vậy thì nên dùng. Bảng `processed_event` là cách chung cho những việc không có khóa tự nhiên, như trừ kho.

> DB chỉ chống trùng được cho những gì **nằm trong DB**. `warehouseClient.reserve()` là API bên ngoài, rollback không hủy được nó. Việc gọi ra ngoài phải truyền idempotency key (ví dụ `eventId`) để bên kia tự chống trùng (bài 22), hoặc chuyển ra khỏi listener qua outbox.

### Cách 2: Giữ thứ tự bằng key, và bỏ qua event cũ bằng version

**Phía gửi**: dùng `orderId` làm key, để mọi event của một đơn vào cùng một partition:

```java
kafkaTemplate.send("order-events", String.valueOf(event.orderId()), event);
```

**Phía nhận**: key đúng rồi vẫn có lúc nhận event cũ, ví dụ khi phía gửi gửi lại một event cũ, hoặc dữ liệu được dựng lại từ đầu. Mỗi event mang `version` của đơn hàng tại thời điểm phát ra (dùng luôn cột `@Version` của entity như bài 18), và consumer chỉ cập nhật khi version mới hơn:

```sql
UPDATE order_tracking
SET status = :status, version = :version
WHERE order_id = :orderId AND version < :version;
-- 0 dòng: event cũ hơn dữ liệu hiện tại → bỏ qua
```

Một câu `UPDATE` này xử lý được cả event trùng lẫn event sai thứ tự, cho loại dữ liệu chỉ cần lưu **trạng thái mới nhất**.

> Tăng số partition của topic là **đổi cách chia key**: `hash(key) % 6` khác `hash(key) % 12`. Trong lúc chuyển, event cũ của một đơn có thể còn nằm ở partition cũ trong khi event mới đã vào partition mới. Đây là một lý do nữa để consumer luôn kiểm tra version.

### Cách 3: Đừng để consumer bị đá khỏi group

Nguyên nhân gốc của đợt trùng này là xử lý một lô quá lâu. Có 3 việc cần làm, theo thứ tự ưu tiên:

1. **Bỏ việc chậm ra khỏi listener.** Gọi API bên ngoài trong listener (lại còn trong transaction, bài 63) là chỗ hỏng chính. Listener chỉ ghi DB, việc gọi API kho chạy riêng qua outbox.
2. **Giảm `max.poll.records`** sao cho `max.poll.records × thời gian xử lý một message` thấp hơn hẳn `max.poll.interval.ms`.
3. **Tăng `max.poll.interval.ms`** nếu vẫn có những lô chậm một cách hợp lý. Đổi lại, consumer chết thật thì Kafka cần lâu hơn mới phát hiện được.

### Cách 4: Xử lý message lỗi: retry chặn, retry không chặn, dead letter topic

Mặc định, `DefaultErrorHandler` của Spring Kafka thử lại một message lỗi thêm 9 lần, không có khoảng chờ, rồi ghi log và **bỏ qua** message đó. Với dữ liệu quan trọng thì bỏ qua là mất dữ liệu. Nên cấu hình lại:

| | Retry chặn (`DefaultErrorHandler` + backoff) | Retry không chặn (`@RetryableTopic`) |
|---|---|---|
| Cách làm | Thử lại ngay trên partition đó, theo backoff | Đẩy message lỗi sang topic `-retry`, xử lý tiếp message sau |
| Thứ tự | **Giữ** thứ tự | **Mất** thứ tự: message sau vượt lên message đang retry |
| Ảnh hưởng | Một message lỗi chặn cả partition trong lúc retry | Partition không bị chặn |
| Hợp với | Event cần thứ tự (trạng thái đơn), lỗi tạm thời ngắn | Event độc lập, lỗi kéo dài (API ngoài chết lâu) |

Cả hai cách đều nên kết thúc ở **dead letter topic (DLT)**: retry hết lần mà vẫn lỗi thì đẩy sang DLT, kèm header ghi lại exception, rồi có cảnh báo và có công cụ để xử lý lại. Lỗi chắc chắn không sửa được bằng cách thử lại (message sai định dạng, dữ liệu không hợp lệ) thì nên đẩy thẳng sang DLT, không retry.

### So sánh các cách làm

| Cách làm | Ưu điểm | Nhược điểm | Khi nào chọn |
|---|---|---|---|
| Không làm gì, tin vào Kafka | Code đơn giản | Trùng khi rebalance, crash, deploy | Không nên, trừ khi xử lý trùng vô hại (ví dụ ghi cache) |
| Unique constraint trên dữ liệu nghiệp vụ | Không cần bảng phụ, DB chặn tận gốc | Chỉ dùng được khi có khóa tự nhiên | Tạo bản ghi theo `orderId`, `paymentRef` (bài 34) |
| **Bảng `processed_event`** | Dùng được cho mọi loại xử lý | Thêm một lần ghi mỗi message, phải dọn bảng định kỳ | Cập nhật cộng dồn: trừ kho, cộng điểm |
| **Key + kiểm tra `version`** | Xử lý cả trùng lẫn sai thứ tự trong một câu `UPDATE` | Event phải mang version. Chỉ hợp với dữ liệu "trạng thái mới nhất" | Projection, đồng bộ trạng thái |
| Kafka transactions (exactly-once) | Không trùng trong luồng đọc Kafka → ghi Kafka | Không bao được việc ghi DB hay gọi API | Stream processing thuần Kafka (Kafka Streams) |

---

## 4. Code sau khi sửa

**Event**: mang `eventId` và `version`.

```java
public sealed interface OrderEvent {
    UUID eventId();
    long orderId();
    long version();

    record OrderConfirmed(UUID eventId, long orderId, long version, List<Item> items) implements OrderEvent {}
    record OrderShipped(UUID eventId, long orderId, long version) implements OrderEvent {}
    record OrderDelivered(UUID eventId, long orderId, long version) implements OrderEvent {}
}
```

Phần chuyển JSON thành đúng loại `OrderEvent` (Jackson `@JsonTypeInfo` trên sealed interface, hoặc đọc type từ header như bài 34) lược bỏ cho gọn.

**Phía gửi**: key là `orderId` (relay outbox như bài 34, dùng `aggregateId` làm key).

```java
kafka.send("order-events", String.valueOf(event.orderId()), toJson(event)).get(5, TimeUnit.SECONDS);
```

**Phía nhận:**

```java
@Component
@RequiredArgsConstructor
public class OrderEventListener {

    private static final String GROUP = "inventory-service";

    private final ProcessedEventRepository processedRepo;
    private final StockService stockService;
    private final OrderTrackingRepository trackingRepo;
    private final OutboxRepository outboxRepo;

    @KafkaListener(topics = "order-events", groupId = GROUP, concurrency = "3")
    @Transactional
    public void on(OrderEvent event) {
        switch (event) {
            case OrderEvent.OrderConfirmed e -> {
                if (processedRepo.markProcessed(GROUP, e.eventId()) == 0) {
                    return;                                          // ✓ đã trừ kho cho event này rồi
                }
                stockService.decrease(e.items());
                outboxRepo.save(OutboxEvent.reserveWarehouse(e));    // gọi API kho chạy riêng, có idempotency key
            }
            case OrderEvent.OrderShipped e ->
                    trackingRepo.applyIfNewer(e.orderId(), TrackingStatus.SHIPPED, e.version());
            case OrderEvent.OrderDelivered e ->
                    trackingRepo.applyIfNewer(e.orderId(), TrackingStatus.DELIVERED, e.version());
        }
    }
}

public interface OrderTrackingRepository extends JpaRepository<OrderTracking, Long> {

    @Modifying
    @Query("""
            update OrderTracking t set t.status = :status, t.version = :version
            where t.orderId = :orderId and t.version < :version
            """)
    int applyIfNewer(long orderId, TrackingStatus status, long version);
}
```

Để gọn, ví dụ bỏ qua trường hợp `order_tracking` chưa có dòng của đơn: thực tế thì dòng được tạo lúc nhận `OrderConfirmed`, hoặc dùng `INSERT ... ON CONFLICT (order_id) DO UPDATE ... WHERE order_tracking.version < EXCLUDED.version`.

**Cấu hình consumer và xử lý lỗi:**

```yaml
spring:
  kafka:
    consumer:
      max-poll-records: 50                 # 50 × ~50ms ≈ 2,5 giây mỗi lô, xa ngưỡng 5 phút
      properties:
        max.poll.interval.ms: 300000
    producer:
      acks: all                            # Kafka client 3.x đã mặc định acks=all + enable.idempotence=true
```

```java
@Configuration
class KafkaErrorConfig {

    @Bean
    DefaultErrorHandler errorHandler(KafkaTemplate<Object, Object> template) {
        var recoverer = new DeadLetterPublishingRecoverer(template);          // mặc định gửi sang <topic>.DLT
        var backOff = new ExponentialBackOffWithMaxRetries(4);
        backOff.setInitialInterval(1_000);
        backOff.setMultiplier(2.0);                                           // 1s, 2s, 4s, 8s

        var handler = new DefaultErrorHandler(recoverer, backOff);
        handler.addNotRetryableExceptions(InvalidEventException.class);       // dữ liệu sai: sang DLT ngay
        return handler;
    }
}
```

Spring Boot tự gắn bean `CommonErrorHandler` này vào listener container factory mặc định. Retry ở đây là **retry chặn**, nên giữ được thứ tự trong partition. Đổi lại, thời gian retry tối đa (1 + 2 + 4 + 8 = 15 giây) cũng được tính vào khoảng giữa 2 lần `poll()`, nên đừng đặt quá dài.

Dọn bảng `processed_event` định kỳ, giữ lâu hơn khoảng thời gian một message có thể bị giao lại. Thường thì giữ bằng hoặc lâu hơn thời gian lưu (retention) của topic:

```sql
DELETE FROM processed_event WHERE processed_at < now() - interval '14 days';
```

### Kiểm chứng: gửi trùng và gửi ngược thứ tự

```java
@SpringBootTest
@Testcontainers
class OrderEventListenerIT {

    @Container @ServiceConnection
    static KafkaContainer kafka = new KafkaContainer(DockerImageName.parse("apache/kafka:3.8.0"));
    @Container @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>("postgres:16");

    @Autowired KafkaTemplate<String, String> kafkaTemplate;
    @Autowired StockRepository stockRepo;
    @Autowired OrderTrackingRepository trackingRepo;

    @Test
    void cungMotEventGui2Lan_khoChiTru1Lan() {
        var event = new OrderConfirmed(UUID.randomUUID(), 981L, 3L, List.of(new Item(SKU, 2)));
        send(event);
        send(event);                                                 // trùng

        await().atMost(Duration.ofSeconds(10)).untilAsserted(() ->
                assertThat(stockRepo.quantityOf(SKU)).isEqualTo(INITIAL - 2));
    }

    @Test
    void deliveredDenTruocShipped_trangThaiVanLaDelivered() {
        send(new OrderDelivered(UUID.randomUUID(), 982L, 6L));
        send(new OrderShipped(UUID.randomUUID(), 982L, 5L));       // đến muộn, version cũ hơn

        await().during(Duration.ofSeconds(2)).atMost(Duration.ofSeconds(10)).untilAsserted(() ->
                assertThat(trackingRepo.findById(982L).orElseThrow().getStatus())
                        .isEqualTo(TrackingStatus.DELIVERED));
    }
}
```

`KafkaContainer` ở đây là `org.testcontainers.kafka.KafkaContainer`, dùng image `apache/kafka`. `@ServiceConnection` cho container này cần Spring Boot 3.4 trở lên. Bản Boot cũ hơn thì dùng `org.testcontainers.containers.KafkaContainer` với image `confluentinc/cp-kafka`.

Ở production, theo dõi 3 chỉ số: **consumer lag** (số message đang chờ xử lý), **số lần rebalance**, và **số message trong DLT**. DLT có message mới là phải có người xem.

---

## Câu chuyện STAR mẫu

> Thay bằng số liệu và bối cảnh dự án của bạn.

- **Situation:** Hôm flash sale, tải tăng khoảng 8 lần. Consumer bên kho bị rebalance liên tục, tồn kho trên hệ thống lệch khoảng 400 sản phẩm so với thực tế, và một số đơn đã giao lại hiện "Đang giao".
- **Task:** Em được giao tìm nguyên nhân, sửa lại tồn kho, và đảm bảo consumer xử lý đúng kể cả khi message bị trùng hoặc đến sai thứ tự.
- **Action:** Từ log `CommitFailedException`, em thấy mỗi lô 500 message phải gọi API kho nên mất khoảng 400 giây, vượt `max.poll.interval.ms`. Em chuyển việc gọi API kho ra outbox, giảm `max.poll.records` xuống 50, thêm bảng `processed_event` để chống trừ kho trùng, sửa phía gửi dùng `orderId` làm key, và cho consumer bỏ qua event có version cũ hơn. Em cấu hình retry có backoff và dead letter topic thay cho mặc định là bỏ qua message lỗi. Tồn kho được sửa bằng cách đối chiếu bảng `processed_event` với log trừ kho.
- **Result:** Đợt sale tiếp theo tải cao hơn khoảng 10 lần ngày thường mà không có lần rebalance nào do quá `max.poll.interval.ms`, tồn kho khớp khi kiểm kê. Test tích hợp gửi trùng và gửi ngược thứ tự được đưa vào CI.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Kafka consumer xử lý trùng message hoặc sai thứ tự, bạn xử lý thế nào?"*

> "Kafka mặc định cho at-least-once: consumer xử lý xong mới commit offset, nên nếu nó chết, bị rebalance hay bị deploy trước khi commit thì message được giao lại. Phía gửi cũng có thể gửi lại, ví dụ relay outbox. Vì vậy em coi consumer idempotent là bắt buộc. Có khóa tự nhiên thì em dùng unique constraint. Không có thì em dùng bảng `processed_event` lưu `eventId`, ghi trong cùng transaction với việc nghiệp vụ.
>
> Về thứ tự, Kafka chỉ đảm bảo thứ tự trong một partition. Nên event của cùng một thực thể phải có cùng key, ví dụ `orderId`. Phía nhận em vẫn kiểm tra version: chỉ cập nhật khi version của event mới hơn dữ liệu đang có. Một câu `UPDATE ... WHERE version < :version` xử lý được cả trùng lẫn sai thứ tự.
>
> Em cũng chú ý việc xử lý lỗi: mặc định Spring Kafka retry vài lần rồi bỏ qua message, nên em cấu hình backoff và dead letter topic. Ở dự án trước, consumer bên kho gọi API ngoài ngay trong listener, mỗi lô mất quá 5 phút nên bị rebalance liên tục và trừ kho 2 lần. Em chuyển việc gọi API ra outbox, giảm `max.poll.records`, thêm chống trùng và kiểm tra version. Từ đó không còn bị lệch kho nữa."

---

## 6. Câu hỏi đào sâu

**"Kafka có exactly-once mà, sao vẫn phải tự chống trùng?"**

> Exactly-once của Kafka (idempotent producer + transactions + `isolation.level=read_committed`) chỉ đảm bảo trong phạm vi **đọc từ Kafka, ghi vào Kafka**: offset và message ghi ra được commit cùng nhau. Còn khi consumer ghi vào PostgreSQL hay gọi API, thì DB và Kafka là 2 hệ thống riêng, không chung transaction, và vẫn có khoảng hở giữa "DB đã commit" và "offset đã commit". Nên với kiểu consumer ghi DB phổ biến trong dự án Spring, vẫn phải tự làm idempotent.
>
> Idempotent producer, mặc định bật từ Kafka client 3.0, chỉ chống trùng do **producer tự retry** khi gửi. Nó không chống được việc ứng dụng gửi lại cùng một event lần nữa.

**"Muốn xử lý nhanh hơn thì tăng `concurrency` lên được không?"**

> Mỗi partition chỉ được giao cho một consumer trong group tại một thời điểm. Nên số thread xử lý song song có ích tối đa bằng số partition. Topic có 6 partition mà đặt `concurrency = 10` thì 4 thread ngồi không. Muốn tăng nữa thì phải tăng số partition, mà tăng partition thì đổi cách chia key như đã nói ở mục 3.
>
> Cách khác là xử lý song song **bên trong** một partition nhưng vẫn giữ thứ tự theo key, ví dụ thư viện Confluent Parallel Consumer. Nhưng thường thì làm cho mỗi message nhanh hơn (bỏ việc gọi API ra khỏi listener) hiệu quả hơn nhiều.

**"Message trong DLT thì xử lý thế nào?"**

> DLT phải có cảnh báo, không thì nó chỉ là một chỗ chứa dữ liệu bị mất mà không ai biết. Mỗi message trong DLT có header ghi exception và topic, partition, offset gốc, nên biết được vì sao nó lỗi. Sửa xong nguyên nhân (deploy bản sửa bug, bổ sung dữ liệu thiếu) thì đẩy lại message vào topic gốc bằng một công cụ hoặc một endpoint nội bộ. Đẩy lại được an toàn chính là nhờ consumer idempotent.
>
> Một lưu ý với event cần thứ tự: message nằm trong DLT thì các event sau của cùng thực thể đó vẫn được xử lý tiếp. Khi đẩy lại, kiểm tra version sẽ bỏ qua nó nếu nó đã cũ, và đó thường là hành vi mình muốn.

---

## 7. Ghi nhớ nhanh

- Kafka = **at-least-once**: trùng khi rebalance, crash, deploy, hoặc phía gửi gửi lại. **Consumer nào cũng phải idempotent.**
- Xử lý một lô lâu hơn `max.poll.interval.ms` (mặc định 5 phút) thì bị đá khỏi group → **cả lô bị xử lý lại**. Đừng gọi API chậm trong listener, giảm `max.poll.records`.
- Thứ tự chỉ có **trong một partition**: event cùng thực thể phải **cùng key**. Phía nhận vẫn kiểm tra `version` (`UPDATE ... WHERE version < :version`).
- Chống trùng: có khóa tự nhiên thì dùng unique constraint, không có thì dùng bảng `processed_event` ghi **cùng transaction**.
- Lỗi: mặc định Spring Kafka retry 9 lần rồi **bỏ qua**. Cấu hình backoff + **DLT** + cảnh báo. Retry chặn giữ thứ tự, `@RetryableTopic` thì không.
- Exactly-once của Kafka chỉ trong phạm vi Kafka → Kafka. Có ghi DB hay gọi API thì vẫn phải tự chống trùng.
