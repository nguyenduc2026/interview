---
title: "Cuối tháng kế toán báo lệch 47 triệu giữa đơn hàng và thanh toán"
number: 40
read_time: 12
frequency: 3
level: Mid–Senior
description: "Outbox và consumer idempotent giảm được lệch dữ liệu giữa 2 service, nhưng không đưa về 0. Cách viết job đối soát: chọn nguồn sự thật, so sánh theo cửa sổ thời gian, phân loại chỗ lệch, tự sửa an toàn qua đúng luồng nghiệp vụ, và biết lúc nào phải dừng để người xử lý."
tags:
  - microservices
  - reconciliation
  - data-consistency
  - postgresql
---

# Bài 40: Cuối tháng kế toán báo lệch 47 triệu giữa đơn hàng và thanh toán

> **Phần 7: Bài toán thực tế ở dự án** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, PostgreSQL, ShedLock
>
> **Sau bài này bạn trả lời được:** Dữ liệu giữa 2 service bị lệch thì phát hiện bằng cách nào? Viết job đối soát (reconciliation) ra sao? Sửa dữ liệu lệch thế nào cho an toàn?

---

## 1. Bối cảnh

Hệ thống có 2 service: `order-service` giữ đơn hàng, `payment-service` giữ giao dịch thanh toán. Hai bên đồng bộ với nhau qua Kafka theo kiểu Saga (bài 34). Đối soát cuối tháng 11, kế toán gửi email:

> "Tổng tiền các đơn **đã thanh toán** bên hệ thống đơn hàng lớn hơn tổng giao dịch **thành công** bên thanh toán khoảng **47 triệu**. Nhờ team kỹ thuật kiểm tra."

Không ai biết chính xác là đơn nào. Hai team mất 3 ngày viết query tay, xuất Excel từ 2 database rồi `VLOOKUP`. Cuối cùng tìm ra 38 đơn, chia thành 3 nhóm:

| Nhóm | Số đơn | Hậu quả | Nguyên nhân tìm được |
|---|---|---|---|
| Đơn `PAID`, nhưng bên thanh toán không có giao dịch thành công | 21 | **Đã giao hàng mà chưa thu tiền** | CSKH sửa tay `UPDATE orders SET status = 'PAID'` khi khách gửi ảnh chụp chuyển khoản |
| Thanh toán thành công, nhưng đơn vẫn `PENDING` rồi bị hủy tự động | 12 | **Khách bị trừ tiền, không có hàng** | Luồng callback cũ gửi event bằng `@TransactionalEventListener`, pod bị tắt khi deploy thì mất event |
| Số tiền 2 bên khác nhau vài nghìn đồng | 5 | Lệch sổ sách | Consumer làm tròn tiền giảm giá khác cách bên đơn hàng, lỗi bị `catch` rồi chỉ ghi log |

Câu hỏi của trưởng nhóm: *"Ba lỗi này khác nhau hoàn toàn. Sửa xong 3 lỗi này thì tháng sau sẽ có lỗi thứ tư. Làm sao để mình biết **trước** kế toán?"*

---

## 2. Vì sao xảy ra: lệch dữ liệu là chuyện sẽ xảy ra

Ở bài 34, Outbox và consumer idempotent giúp event **không bị mất** trong luồng chính. Nhưng 3 nguyên nhân trên đều nằm **ngoài** luồng chính:

```
            Phòng ngừa                       Phát hiện                    Sửa
  ┌───────────────────────────┐      ┌────────────────────┐      ┌──────────────────┐
  │ Outbox, idempotent,       │      │ Job đối soát định  │      │ Sửa qua đúng     │
  │ version, transaction      │ ───► │ kỳ so sánh 2 bên,  │ ───► │ luồng nghiệp vụ, │
  │ → GIẢM số ca lệch         │      │ tìm ca còn sót     │      │ có ghi vết       │
  └───────────────────────────┘      └────────────────────┘      └──────────────────┘
       không bao giờ về 0:                                          và tìm nguyên nhân
       sửa tay DB, bug mới, luồng cũ,                               gốc để phòng ngừa
       service bên thứ ba, deploy giữa chừng                        tốt hơn
```

Trong hệ thống phân tán, các service **được phép lệch tạm thời** (eventual consistency): Payment vừa thành công, vài giây sau Order mới nhận event. Cái cần bắt là lệch **lâu dài**: lệch quá một khoảng thời gian hợp lý mà vẫn chưa tự khớp.

Trước khi đối soát phải trả lời một câu: **khi 2 bên mâu thuẫn, bên nào đúng?** Mỗi loại dữ liệu có một **nguồn sự thật** (source of truth):

- Tiền đã thu hay chưa: `payment-service`, và xa hơn nữa là cổng thanh toán hoặc ngân hàng.
- Đơn đã giao hay chưa: `order-service`, và xa hơn nữa là đơn vị vận chuyển.

Đối soát luôn đi từ nguồn sự thật sang bên còn lại. Đơn `PAID` mà Payment không có giao dịch thì **đơn sai**, không phải Payment thiếu.

Quy tắc rút ra: **trong hệ thống phân tán, phải có job đối soát chủ động tìm chỗ lệch giữa các service, so với nguồn sự thật của từng loại dữ liệu. Đừng chờ kế toán hay khách hàng phát hiện.**

---

## 3. Các cách làm

### Cách 1: So sánh từng bản ghi theo cửa sổ thời gian

Mỗi đêm, lấy dữ liệu của ngày hôm trước từ cả 2 bên, ghép theo `order_id`, rồi so sánh:

```
order-service:   orders tạo trong [hôm qua 00:00, hôm nay 00:00)       ┐
payment-service: payments tạo trong cùng khoảng (qua API nội bộ)      ├─► ghép theo order_id → danh sách chỗ lệch
                                                                       ┘
```

Ba chi tiết quyết định job có dùng được hay không:

- **Chừa khoảng đệm.** Không đối soát dữ liệu vừa mới tạo, vì nó có thể đang trên đường đồng bộ. Job chạy lúc 2h sáng cho dữ liệu đến 0h là đã có 2 tiếng đệm. Job chạy mỗi giờ thì bỏ qua dữ liệu của 30 phút gần nhất.
- **Kiểm tra lại từng chỗ lệch trước khi ghi nhận.** Đơn tạo lúc 23:59:59, payment tạo lúc 00:00:01, nên mỗi bên rơi vào một cửa sổ khác nhau. Mỗi chỗ lệch tìm được phải tra lại riêng lẻ ở cả 2 bên rồi mới coi là lệch thật.
- **Lấy dữ liệu theo trang** (keyset, bài 20) và chỉ lấy các cột cần so sánh. Một ngày khoảng 100.000 đơn thì so sánh trong bộ nhớ vẫn nhẹ.

### Cách 2: So sánh tổng trước, chỉ đi vào chi tiết khi lệch

Khi dữ liệu lớn (hàng chục triệu dòng), đừng so từng dòng ngay. Chia thành nhóm theo một khóa **chung cho cả 2 bên**, so số lượng và tổng tiền của từng nhóm, rồi chỉ so từng dòng trong nhóm bị lệch:

```sql
-- Chạy ở cả 2 bên, cùng cách chia nhóm
SELECT order_id % 100 AS bucket, count(*), sum(amount)
FROM payment
WHERE status = 'SUCCEEDED'
  AND order_created_at >= :from AND order_created_at < :to   -- payment lưu kèm thời điểm tạo đơn
GROUP BY 1;
```

Chia nhóm theo giờ tạo **riêng** của mỗi bên là sai: một đơn tạo lúc 10:59:59 có payment tạo lúc 11:00:01 sẽ làm cả 2 nhóm lệch.

### Cách 3: Đối soát với bên thứ ba

Với tiền, nguồn sự thật cuối cùng nằm ngoài hệ thống: cổng thanh toán gửi **file đối soát** (settlement report) hằng ngày, liệt kê các giao dịch họ đã ghi nhận. So file đó với bảng `payment`, rồi mới so `payment` với `orders`. Rất nhiều ca "khách bị trừ tiền mà hệ thống không biết" chỉ phát hiện được ở bước này, vì callback từ cổng thanh toán chưa bao giờ đến được hệ thống.

### Cách 4: So sánh trong data warehouse bằng SQL

Nếu dữ liệu của các service đã được đổ về một kho dữ liệu chung (qua CDC hoặc ETL), thì đối soát chỉ là một câu `FULL OUTER JOIN`:

```sql
WITH o AS (
    SELECT order_id, status, amount FROM dw.orders
    WHERE created_at >= :from AND created_at < :to
), p AS (
    SELECT order_id, amount FROM dw.payments
    WHERE status = 'SUCCEEDED' AND created_at >= :from AND created_at < :to
)
SELECT coalesce(o.order_id, p.order_id) AS order_id,
       o.status AS order_status, o.amount AS order_amount, p.amount AS paid_amount
FROM o FULL OUTER JOIN p ON p.order_id = o.order_id
WHERE (o.status IN ('PAID', 'SHIPPED', 'DELIVERED') AND p.order_id IS NULL)            -- giao hàng mà chưa thu tiền
   OR (p.order_id IS NOT NULL AND (o.order_id IS NULL OR o.status IN ('PENDING', 'CANCELLED')))
   OR (o.amount <> p.amount);
```

Không phải viết code để lấy dữ liệu, nhưng kết quả chỉ mới như dữ liệu trong kho (thường trễ vài phút đến vài giờ), và phần sửa vẫn phải đi qua service.

### Sửa an toàn: phần quan trọng nhất

Tìm ra chỗ lệch mới là một nửa. Sửa sai còn nguy hiểm hơn không sửa. Có 5 nguyên tắc:

1. **Phân loại trước, mỗi loại có cách xử lý riêng.** Có loại máy tự sửa được, có loại bắt buộc phải có người quyết.
2. **Sửa qua đúng luồng nghiệp vụ, không `UPDATE` thẳng vào DB của service khác.** Đơn `PENDING` mà Payment đã thành công thì gọi đúng hàm `confirmPayment()` mà consumer vẫn gọi. Luồng đó còn trừ kho, gửi email, phát event. `UPDATE` tay thì bỏ qua hết những việc đó, và chính `UPDATE` tay là nguyên nhân của 21 ca ở trên.
3. **Kiểm tra lại ngay trước khi sửa**, và hàm sửa phải idempotent. Từ lúc phát hiện đến lúc sửa, event bị chậm có thể đã tới.
4. **Có cầu dao.** Một đêm bình thường có vài chỗ lệch. Nếu đêm nay có 3.000 chỗ thì nhiều khả năng job đối soát hoặc API đang lỗi, chứ không phải dữ liệu lệch. Vượt ngưỡng thì **dừng tự sửa**, chỉ báo động.
5. **Ghi vết mọi chỗ lệch và mọi lần sửa** vào một bảng: phát hiện lúc nào, loại gì, ai hoặc job nào sửa, sửa thế nào. Kế toán và kiểm toán sẽ hỏi.

| Loại lệch | Ví dụ | Xử lý |
|---|---|---|
| Payment thành công, đơn còn `PENDING` | Event bị mất | **Tự sửa**: gọi `confirmPayment()` qua luồng chuẩn |
| Đơn đã thanh toán, không có payment thành công | Sửa tay, bug | **Người xử lý, khẩn**: chặn giao hàng nếu chưa giao, liên hệ khách |
| Payment thành công, đơn đã hủy | Hủy tự động khi event đến muộn | **Người quyết**: khôi phục đơn hay hoàn tiền |
| Số tiền khác nhau | Lệch cách làm tròn | **Người xử lý** + tìm bug |
| Có payment, không tìm thấy đơn | Gọi sai `order_id`, dữ liệu rác | **Người xử lý** |

### So sánh các cách làm

| Cách làm | Ưu điểm | Nhược điểm | Khi nào chọn |
|---|---|---|---|
| Đối soát tay khi có người báo | Không tốn công làm trước | Phát hiện muộn, tốn nhiều người, dễ sót | Không nên dùng làm cách chính |
| **So sánh từng bản ghi theo cửa sổ** | Chính xác đến từng đơn, dễ hiểu | Tốn tài nguyên khi dữ liệu rất lớn | Mặc định, đến vài trăm nghìn bản ghi mỗi ngày |
| So sánh tổng trước, chi tiết sau | Nhẹ với dữ liệu rất lớn | Phải chọn khóa chia nhóm chung cho 2 bên | Hàng chục triệu bản ghi |
| Đối soát với file của bên thứ ba | Bắt được lỗi mà 2 service nội bộ đều không thấy | Phụ thuộc định dạng và giờ gửi file của đối tác | Bắt buộc với dữ liệu tiền |
| SQL trên data warehouse | Viết nhanh, linh hoạt | Dữ liệu trễ, vẫn phải sửa qua service | Đã có sẵn kho dữ liệu chung |

---

## 4. Code sau khi sửa

Job chạy trong `order-service` lúc 2h sáng, lấy dữ liệu payment qua API nội bộ của `payment-service`.

**Các loại chỗ lệch**: dùng sealed interface để `switch` phải xử lý đủ mọi loại:

```java
public sealed interface Mismatch {
    long orderId();

    record PaymentNotApplied(long orderId, String paymentRef) implements Mismatch {}
    record PaidWithoutPayment(long orderId, BigDecimal orderAmount) implements Mismatch {}
    record ChargedButCancelled(long orderId, String paymentRef, BigDecimal paidAmount) implements Mismatch {}
    record AmountMismatch(long orderId, BigDecimal orderAmount, BigDecimal paidAmount) implements Mismatch {}
    record PaymentWithoutOrder(long orderId, String paymentRef) implements Mismatch {}
}
```

**So sánh**: hàm thuần, không gọi DB, nên unit test dễ:

```java
public record OrderSnapshot(long orderId, OrderStatus status, BigDecimal amount) {}
public record PaymentSnapshot(long orderId, PaymentStatus status, BigDecimal amount, String paymentRef) {}

class OrderPaymentComparator {

    List<Mismatch> compare(Map<Long, OrderSnapshot> orders, Map<Long, PaymentSnapshot> payments) {
        var result = new ArrayList<Mismatch>();

        for (OrderSnapshot o : orders.values()) {
            PaymentSnapshot p = payments.get(o.orderId());
            boolean paid = p != null && p.status() == PaymentStatus.SUCCEEDED;

            switch (o.status()) {
                case PAID, SHIPPED, DELIVERED -> {
                    if (!paid) result.add(new Mismatch.PaidWithoutPayment(o.orderId(), o.amount()));
                    else if (o.amount().compareTo(p.amount()) != 0)
                        result.add(new Mismatch.AmountMismatch(o.orderId(), o.amount(), p.amount()));
                }
                case PENDING -> {
                    if (paid) result.add(new Mismatch.PaymentNotApplied(o.orderId(), p.paymentRef()));
                }
                case CANCELLED -> {
                    if (paid) result.add(new Mismatch.ChargedButCancelled(o.orderId(), p.paymentRef(), p.amount()));
                }
            }
        }
        payments.values().stream()
                .filter(p -> p.status() == PaymentStatus.SUCCEEDED && !orders.containsKey(p.orderId()))
                .forEach(p -> result.add(new Mismatch.PaymentWithoutOrder(p.orderId(), p.paymentRef())));
        return result;
    }
}
```

Payment đã hoàn tiền thì có trạng thái `REFUNDED` chứ không phải `SUCCEEDED`, nên đơn `CANCELLED` có payment `REFUNDED` là khớp.

**Job**: kiểm tra lại, ghi nhận, tự sửa có giới hạn:

```java
@Component
@RequiredArgsConstructor
@Slf4j
public class OrderPaymentReconciliationJob {

    private static final ZoneId VN = ZoneId.of("Asia/Ho_Chi_Minh");
    private static final int AUTO_FIX_LIMIT = 50;                 // cầu dao

    private final OrderSnapshotReader orderReader;                // đọc orders theo trang
    private final PaymentClient paymentClient;                    // GET /internal/payments?from&to, theo trang
    private final OrderPaymentComparator comparator;
    private final ReconciliationIssueRepository issueRepo;
    private final PaymentConfirmationService confirmation;        // đúng service mà Kafka consumer gọi
    private final AlertService alerts;

    @Scheduled(cron = "0 0 2 * * *", zone = "Asia/Ho_Chi_Minh")
    @SchedulerLock(name = "order-payment-reconciliation", lockAtMostFor = "PT2H")
    public void run() {
        LocalDate day = LocalDate.now(VN).minusDays(1);
        Instant from = day.atStartOfDay(VN).toInstant();
        Instant to = from.plus(Duration.ofDays(1));

        List<Mismatch> found = comparator.compare(orderReader.read(from, to), paymentClient.list(from, to));
        List<Mismatch> confirmed = found.stream().filter(this::stillMismatched).toList();   // tra lại từng ca

        confirmed.forEach(m -> issueRepo.openIfAbsent(day, m));    // ON CONFLICT DO NOTHING: chạy lại không trùng

        long autoFixable = confirmed.stream().filter(m -> m instanceof Mismatch.PaymentNotApplied).count();
        boolean breakerOpen = autoFixable > AUTO_FIX_LIMIT;
        if (breakerOpen) {
            alerts.critical("Đối soát %s: %d ca cần tự sửa, vượt ngưỡng %d. Dừng tự sửa, cần kiểm tra."
                    .formatted(day, autoFixable, AUTO_FIX_LIMIT));
        }

        for (Mismatch m : confirmed) {
            switch (m) {
                case Mismatch.PaymentNotApplied p when !breakerOpen -> {
                    confirmation.confirmPayment(p.orderId(), p.paymentRef());     // idempotent, chỉ đổi từ PENDING
                    issueRepo.markAutoFixed(p.orderId(), p.getClass().getSimpleName());
                }
                case Mismatch.PaymentNotApplied p -> { }                         // cầu dao mở: để người xử lý
                case Mismatch.PaidWithoutPayment p -> alerts.urgent("Đơn %d đã PAID nhưng chưa thu tiền".formatted(p.orderId()));
                case Mismatch.ChargedButCancelled c -> alerts.high("Đơn %d đã hủy nhưng khách bị trừ %s".formatted(c.orderId(), c.paidAmount()));
                case Mismatch.AmountMismatch a -> alerts.high("Đơn %d lệch tiền: %s / %s".formatted(a.orderId(), a.orderAmount(), a.paidAmount()));
                case Mismatch.PaymentWithoutOrder w -> alerts.high("Payment %s không có đơn".formatted(w.paymentRef()));
            }
        }
        log.info("reconciliation day={} found={} confirmed={} autoFixable={} breakerOpen={}",
                day, found.size(), confirmed.size(), autoFixable, breakerOpen);
    }

    private boolean stillMismatched(Mismatch m) { ... }   // tra lại order + payment theo orderId, so sánh lại
}
```

Bảng ghi vết:

```sql
CREATE TABLE reconciliation_issue (
    id           BIGSERIAL    PRIMARY KEY,
    run_date     DATE         NOT NULL,
    order_id     BIGINT       NOT NULL,
    type         VARCHAR(40)  NOT NULL,
    detail       JSONB        NOT NULL,
    status       VARCHAR(20)  NOT NULL DEFAULT 'OPEN',   -- OPEN, AUTO_FIXED, RESOLVED, IGNORED
    resolved_by  VARCHAR(100),
    note         TEXT,
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT now(),
    resolved_at  TIMESTAMPTZ
);
-- Mỗi đơn chỉ có tối đa một issue đang mở cho mỗi loại
CREATE UNIQUE INDEX uq_issue_open ON reconciliation_issue (order_id, type) WHERE status = 'OPEN';
```

Ngoài job chạy đêm, thêm một bản chạy mỗi giờ chỉ cho loại `PaymentNotApplied`, cửa sổ là 24 giờ gần nhất và bỏ qua 30 phút cuối, để khách bị trừ tiền mà đơn chưa xác nhận được xử lý trong vòng một tiếng thay vì phải chờ sáng hôm sau.

### Kiểm chứng: cài sẵn chỗ lệch rồi xem job có bắt được không

Unit test cho comparator, mỗi loại lệch một case:

```java
@Test
void donPaid_khongCoPayment_laPaidWithoutPayment() {
    var orders = Map.of(1L, new OrderSnapshot(1L, OrderStatus.PAID, new BigDecimal("500000")));

    assertThat(comparator.compare(orders, Map.of()))
            .containsExactly(new Mismatch.PaidWithoutPayment(1L, new BigDecimal("500000")));
}

@Test
void donCancelled_paymentRefunded_laKhop() {
    var orders = Map.of(2L, new OrderSnapshot(2L, OrderStatus.CANCELLED, new BigDecimal("300000")));
    var payments = Map.of(2L, new PaymentSnapshot(2L, PaymentStatus.REFUNDED, new BigDecimal("300000"), "PAY-2"));

    assertThat(comparator.compare(orders, payments)).isEmpty();
}
```

Trên staging, cài sẵn mỗi loại lệch vài ca (tắt consumer rồi tạo payment, sửa tay vài đơn), chạy job, và kiểm tra: đúng các ca đó được ghi vào `reconciliation_issue`, ca `PaymentNotApplied` được tự sửa và đơn chuyển sang `CONFIRMED` kèm đủ email, trừ kho. Chạy job lần 2 thì không sinh thêm issue trùng.

Lần chạy đầu tiên trên dữ liệu 3 tháng trước đó tìm ra thêm khoảng 60 ca mà không ai biết. Sau khi sửa 3 nguyên nhân gốc (khóa quyền `UPDATE` tay trên bảng `orders` và thay bằng màn hình xác nhận thanh toán có duyệt, chuyển luồng callback cũ sang outbox, sửa cách làm tròn), số ca lệch mỗi đêm giảm xuống còn 0–2, chủ yếu là loại tự sửa được.

---

## Câu chuyện STAR mẫu

> Thay bằng số liệu và bối cảnh dự án của bạn.

- **Situation:** Đối soát cuối tháng, kế toán báo tổng tiền đơn đã thanh toán lệch khoảng 47 triệu so với giao dịch thành công. Hai team mất 3 ngày so tay bằng Excel mới tìm ra 38 đơn lệch, trong đó 21 đơn đã giao hàng mà chưa thu tiền.
- **Task:** Em được giao tìm nguyên nhân và làm cơ chế để phát hiện lệch trong vòng một ngày, thay vì chờ đến cuối tháng.
- **Action:** Em viết job đối soát chạy hằng đêm, so đơn hàng với payment theo `order_id` cho từng ngày, có khoảng đệm và tra lại từng ca trước khi ghi nhận. Em phân loại chỗ lệch bằng sealed interface: loại "đã thu tiền nhưng đơn chưa xác nhận" được tự sửa bằng đúng hàm mà consumer dùng, có cầu dao dừng lại khi quá 50 ca. Các loại khác được ghi vào bảng issue và báo cho CSKH và kế toán. Từ các ca tìm được, em lần ra 3 nguyên nhân gốc và sửa cả 3, trong đó có việc bỏ quyền `UPDATE` tay trên bảng đơn hàng.
- **Result:** Lần chạy đầu tìm thêm khoảng 60 ca cũ chưa ai biết. Sau 2 tháng, số ca lệch mỗi đêm còn 0–2, phần lớn tự sửa được. Đối soát cuối tháng của kế toán từ 3 ngày còn khoảng nửa ngày, chủ yếu là đọc báo cáo của job.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Dữ liệu giữa 2 service bị lệch nhau, bạn phát hiện và xử lý thế nào?"*

> "Em coi lệch dữ liệu giữa các service là chuyện sẽ xảy ra, chứ không phải chuyện có thể loại bỏ hoàn toàn. Outbox với consumer idempotent giảm được rất nhiều, nhưng vẫn còn những nguồn nằm ngoài luồng chính: người sửa tay DB, bug mới, luồng cũ chưa chuyển sang outbox. Nên ngoài phòng ngừa, phải có một lớp phát hiện là job đối soát.
>
> Đầu tiên em xác định nguồn sự thật cho từng loại dữ liệu, ví dụ tiền thì theo payment, sâu hơn nữa là file đối soát của cổng thanh toán. Job chạy hằng đêm, lấy dữ liệu của một cửa sổ thời gian từ cả 2 bên, ghép theo khóa chung rồi so sánh. Em chừa khoảng đệm cho dữ liệu đang đồng bộ, và tra lại từng ca trước khi ghi nhận. Dữ liệu quá lớn thì so tổng theo nhóm trước, chỉ đi vào chi tiết ở nhóm bị lệch.
>
> Phần sửa em làm rất cẩn thận. Chỉ loại nào rõ ràng thì mới tự sửa, và sửa bằng đúng luồng nghiệp vụ chứ không `UPDATE` thẳng vào DB, có cầu dao khi số ca bất thường, và mọi thứ được ghi vào bảng issue. Loại nào liên quan tới tiền mà cần quyết định thì chuyển cho người.
>
> Ở dự án trước, kế toán phát hiện lệch 47 triệu vào cuối tháng, hai team mất 3 ngày so tay. Sau khi có job đối soát, số ca lệch được phát hiện ngay ngày hôm sau, và từ các ca đó em tìm và sửa được 3 nguyên nhân gốc."

---

## 6. Câu hỏi đào sâu

**"Sao không gọi đồng bộ giữa 2 service cho chắc, để khỏi phải đối soát?"**

> Gọi đồng bộ cũng không hết lệch. Ở bài 34 đã thấy: gọi REST trong transaction, gặp timeout là không biết bên kia đã làm hay chưa, và đó lại là một nguồn lệch khác. Đồng bộ còn làm 2 service phụ thuộc vào nhau: Payment chậm thì Order chậm, Payment chết thì không đặt được hàng. Ngay cả trong một database duy nhất, người ta vẫn đối soát với ngân hàng và đơn vị vận chuyển. Đối soát không phải là thuốc chữa cho kiến trúc bất đồng bộ, mà là lớp kiểm tra cần có ở mọi hệ thống làm việc với tiền.

**"Tự sửa có nguy hiểm không? Nếu chính job đối soát có bug thì sao?"**

> Có, và đó là lý do có cầu dao và giới hạn loại được tự sửa. Em chỉ cho tự sửa loại có hướng sửa rõ ràng, sửa theo chiều của nguồn sự thật, và dùng đúng hàm idempotent của luồng chính, nên dù job chạy 2 lần cũng không sai thêm. Job mới thì cho chạy ở chế độ chỉ báo cáo, không sửa gì, khoảng 1–2 tuần, đối chiếu kết quả với người, rồi mới bật tự sửa. Số ca trong một đêm vượt ngưỡng thì job dừng hẳn việc sửa: một đêm có 3.000 ca lệch thì gần như chắc chắn là job hoặc API đang lỗi, không phải dữ liệu.

**"Đối soát hằng đêm thì chậm quá, có làm gần thời gian thực được không?"**

> Có vài mức. Chạy cùng logic với cửa sổ ngắn hơn, ví dụ mỗi giờ cho 24 giờ gần nhất, bỏ qua 30 phút cuối, chỉ cho những loại cần xử lý nhanh như khách bị trừ tiền mà đơn chưa xác nhận. Hoặc theo dõi theo từng thực thể: đơn ở `PENDING` quá 15 phút thì hỏi lại Payment ngay (bài 34). Gần thời gian thực hoàn toàn thì có thể đọc CDC từ cả 2 database và so sánh theo luồng, nhưng phức tạp hơn nhiều. Em thường kết hợp: kiểm tra theo thực thể cho những ca gấp, và job đối soát đầy đủ hằng đêm để bắt mọi thứ còn lại.

---

## 7. Ghi nhớ nhanh

- Lệch dữ liệu giữa các service **sẽ xảy ra** (sửa tay, bug, luồng cũ, deploy giữa chừng). Phòng ngừa (outbox, idempotent) chỉ **giảm**, cần thêm lớp **phát hiện** là job đối soát.
- Xác định **nguồn sự thật** cho từng loại dữ liệu trước. Với tiền, đối soát tới cả file của cổng thanh toán.
- So sánh theo **cửa sổ thời gian**, ghép theo khóa chung, **chừa khoảng đệm**, **tra lại từng ca** trước khi ghi nhận. Dữ liệu lớn thì so tổng theo nhóm trước.
- Sửa an toàn: **phân loại**, chỉ tự sửa loại rõ ràng, **qua đúng luồng nghiệp vụ** (không `UPDATE` thẳng DB service khác), hàm idempotent, **cầu dao** khi số ca bất thường, **ghi vết** mọi lần sửa.
- Mỗi ca lệch là manh mối cho một **nguyên nhân gốc**. Sửa nguyên nhân gốc, rồi theo dõi số ca lệch mỗi ngày giảm dần về gần 0.
