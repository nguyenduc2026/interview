---
title: "Service 3.000 dòng mà không ai dám sửa"
number: 54
read_time: 12
frequency: 5
level: Mid–Senior
description: "Sửa công thức điểm thưởng làm hoàn tiền thiếu cho 312 đơn hủy. SOLID qua một ví dụ thật: tách class theo người yêu cầu thay đổi (SRP), đảo chiều phụ thuộc vào hạ tầng (DIP), cách tách service an toàn, layered hay hexagonal."
tags:
  - design
  - solid
  - architecture
  - spring
---

# Bài 54: Service 3.000 dòng mà không ai dám sửa

> **Phần 8: Thiết kế code và bảo mật** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring Data JPA, ArchUnit, JUnit 5 + AssertJ
>
> **Sau bài này bạn trả lời được:** SOLID là gì, bạn áp dụng nó thế nào trong dự án? Tách một service quá lớn ra sao cho an toàn? Layered khác hexagonal architecture ở đâu?

---

## 1. Bối cảnh

Ticket của team Marketing: *"Điểm thưởng tính trên giá trị hàng sau giảm giá, **không tính phí ship**."* Việc nhỏ, ước lượng nửa ngày.

Bạn dev mở `OrderService` ra, tìm thấy chỗ tính điểm, sửa một dòng trong method dùng chung, chạy test thấy xanh, release. Một tuần sau, kế toán đối soát cuối tháng:

> "Có **312 đơn hủy** được hoàn tiền thiếu đúng bằng phí ship. Tổng khoảng 9 triệu đồng, CSKH đang phải gọi xin lỗi từng khách."

Đây là `OrderService` lúc đó:

```java
@Service
@RequiredArgsConstructor
public class OrderService {                              // 3.100 dòng, 41 method public

    private final OrderRepository orderRepo;
    private final ProductRepository productRepo;
    private final InventoryService inventoryService;
    private final VoucherService voucherService;
    private final VnpayClient vnpayClient;
    private final MomoClient momoClient;
    private final JavaMailSender mailSender;
    private final LoyaltyPointRepository pointRepo;
    private final InvoiceRepository invoiceRepo;
    private final RestTemplate restTemplate;
    // ... 13 dependency nữa

    public Order placeOrder(PlaceOrderRequest req) { ... }          // dòng 120–480
    public void applyVoucher(Long orderId, String code) { ... }

    @Transactional
    public void cancelOrder(Long orderId, String reason) {          // dòng 900–1.150
        Order order = orderRepo.findById(orderId).orElseThrow();
        ...
        BigDecimal refund = calculateOrderAmount(order);            // ← dùng chung
        vnpayClient.refund(order.getPaymentRef(), refund);
        ...
    }

    public void addLoyaltyPoints(Order order) {                     // dòng 1.700–1.820
        BigDecimal base = calculateOrderAmount(order);              // ← dùng chung
        pointRepo.save(LoyaltyPoint.of(order.getUserId(), base.divide(POINT_RATE, RoundingMode.DOWN)));
    }

    public byte[] exportInvoice(Long orderId) { ... }               // dòng 2.300–2.700
    // ... 36 method public nữa

    private BigDecimal calculateOrderAmount(Order o) {              // dùng ở 7 chỗ
        return o.getSubtotal().subtract(o.getDiscount())
                .add(o.getShippingFee());                           // ✗ ticket Marketing xóa dòng này
    }
}
```

Test có xanh, nhưng `OrderServiceTest` cần 23 `@Mock`, và khoảng 40% test đang bị `@Disabled` vì "setup khó quá, sửa sau". Không test nào kiểm tra số tiền hoàn.

Hỏi trong team thì ai cũng biết file này nguy hiểm. Dev mới được dặn "đừng đụng vào `OrderService` nếu không cần".

---

## 2. Vì sao xảy ra: một class phục vụ nhiều "người ra yêu cầu"

Gom 41 method theo **ai là người yêu cầu thay đổi** thì thấy ngay:

```
                              ┌─ placeOrder, applyVoucher, ...      ← team Bán hàng
                              ├─ cancelOrder, refund, ...           ← team CSKH
OrderService (3.100 dòng) ────┼─ addLoyaltyPoints, ...              ← team Marketing
                              └─ exportInvoice, ...                 ← Kế toán
                                           │
                         calculateOrderAmount()   ← cả 4 nhóm cùng dùng,
                                                    nhưng mỗi nhóm hiểu "giá trị đơn" một kiểu
```

Robert C. Martin định nghĩa **Single Responsibility Principle** là: *một module chỉ nên chịu trách nhiệm với một, và chỉ một, actor* (nhóm người yêu cầu thay đổi). SRP không có nghĩa là "mỗi class làm một việc" hay "class phải ngắn". Nó nghĩa là: **đừng để yêu cầu của Marketing đi qua code của CSKH**.

`calculateOrderAmount()` là ví dụ điển hình của **trùng lặp ngẫu nhiên**. "Số tiền hoàn cho khách" và "giá trị để tính điểm" tình cờ có cùng công thức ở thời điểm viết code, nên ai đó gộp chúng thành một method để "không lặp code". Nhưng hai khái niệm này thay đổi vì hai lý do khác nhau: một bên là tiền khách đã trả, một bên là chính sách marketing. Gộp lại là tự tạo ra một sợi dây vô hình giữa hai team.

Vấn đề thứ hai nằm ở danh sách dependency: `VnpayClient`, `MomoClient`, `JavaMailSender`, `RestTemplate`. Logic nghiệp vụ "hủy đơn" phụ thuộc thẳng vào **chi tiết hạ tầng**. Muốn test luồng hủy đơn thì phải mock cả HTTP client của cổng thanh toán. Đổi từ VNPay sang cổng khác thì phải sửa ngay trong logic hủy đơn. Đây là vi phạm **Dependency Inversion Principle**.

Quy tắc rút ra: **tách class theo người yêu cầu thay đổi, không theo số dòng. Hai đoạn code giống nhau nhưng thay đổi vì hai lý do khác nhau thì để riêng, đừng gộp.**

### SOLID trong một bảng

Interviewer thường hỏi cả 5 chữ. Mỗi chữ nên có sẵn một ví dụ thật:

| Nguyên tắc | Nói ngắn gọn | Ví dụ trong series |
|---|---|---|
| **S**ingle Responsibility | Một class chỉ chịu trách nhiệm với một nhóm người yêu cầu thay đổi | Bài này: tách `OrderService` theo team |
| **O**pen/Closed | Thêm tính năng bằng cách thêm code mới, không sửa code đang chạy đúng | Bài 52: thêm hãng ship = thêm một class Strategy |
| **L**iskov Substitution | Thay class cha bằng class con thì code gọi vẫn chạy đúng | Bài 53: `PushSender` ném `UnsupportedOperationException` là vi phạm |
| **I**nterface Segregation | Không bắt class phụ thuộc vào method nó không dùng | Bài 53: `ChannelSender` chỉ có `send()`, không ép kênh push nhận template |
| **D**ependency Inversion | Logic nghiệp vụ phụ thuộc vào interface do chính nó định nghĩa, hạ tầng implement interface đó | Mục 3 bài này: `PaymentGateway` |

---

## 3. Tách service an toàn

> Đừng viết lại từ đầu. Một class 3.000 dòng sống được 4 năm là vì nó chứa rất nhiều **hành vi ngầm** mà không ai ghi lại: một chỗ làm tròn đặc biệt, một case cho đơn của đối tác lớn. Viết lại một lần là mất những thứ đó mà không ai biết, cho đến khi khách phàn nàn.

### Bước 1: Khóa hành vi hiện tại bằng test

Trước khi di chuyển dòng nào, viết integration test cho các luồng chính, kiểm tra **kết quả** chứ không kiểm tra từng lần gọi mock: đơn được tạo đúng, tiền hoàn đúng, điểm cộng đúng.

```java
@SpringBootTest
class CancelOrderFlowTest {

    @Autowired OrderService orderService;
    @MockitoBean VnpayClient vnpayClient;          // chỉ giả lập phần gọi ra ngoài

    @Test
    void huyDon_hoanDuTienKhachDaTra_gomCaPhiShip() {
        Order order = givenPaidOrder(subtotal("500000"), discount("50000"), shippingFee("30000"));

        orderService.cancelOrder(order.getId(), "Khách đổi ý");

        verify(vnpayClient).refund(order.getPaymentRef(), new BigDecimal("480000"));
    }
}
```

`@MockitoBean` có từ Spring Framework 6.2 (Spring Boot 3.4). Ở Boot 3.4, `@MockBean` cũ bị đánh dấu deprecated. Dự án dùng Boot cũ hơn thì vẫn dùng `@MockBean`. Database nên chạy bằng Testcontainers PostgreSQL (bài 60) để test giống production.

Chỉ cần test này tồn tại từ trước, ticket Marketing đã bị chặn lại ở CI.

### Bước 2: Tách từng nhóm sang service mới, giữ `OrderService` làm facade tạm

Mỗi PR chỉ chuyển **một nhóm** method. `OrderService` tạm thời chỉ chuyển tiếp, nên controller, job và listener đang gọi nó không phải đổi gì:

```java
@Service
@RequiredArgsConstructor
public class OrderService {

    private final CancelOrderService cancelOrderService;
    ...

    /** @deprecated gọi thẳng {@link CancelOrderService#cancel} */
    @Deprecated(forRemoval = true)
    public void cancelOrder(Long orderId, String reason) {
        cancelOrderService.cancel(orderId, reason);        // chỉ chuyển tiếp
    }
}
```

Khi các nhóm đã chuyển hết, sửa dần các chỗ gọi sang service mới (IDE sẽ gạch ngang mọi chỗ gọi method `@Deprecated`), rồi xóa facade.

> **Tách class có thể làm đổi hành vi transaction.** Trong `OrderService` cũ, `placeOrder()` gọi `this.addLoyaltyPoints()`, method này có `@Transactional(propagation = REQUIRES_NEW)` nhưng **chưa bao giờ có tác dụng**, vì là gọi nội bộ, không qua proxy (bài 08). Chuyển `addLoyaltyPoints()` sang `LoyaltyService` thì lời gọi đi qua proxy, và `REQUIRES_NEW` bắt đầu chạy thật: điểm được commit riêng, kể cả khi đơn hàng rollback. Trước mỗi lần tách, tìm hết `@Transactional`, `@Async`, `@Cacheable` trên method sắp chuyển, và hỏi: *"trước đây nó có thực sự chạy không?"*

### Bước 3: Tách các khái niệm bị gộp nhầm

Thay `calculateOrderAmount()` bằng 2 khái niệm có tên rõ ràng, mỗi khái niệm nằm ở nơi nó thuộc về:

```java
@Entity
public class Order {
    ...
    /** Số tiền khách đã trả. Dùng cho hoàn tiền, đối soát. Không phụ thuộc chính sách marketing. */
    public BigDecimal paidAmount() {
        return subtotal.subtract(discount).add(shippingFee);
    }
}

@Component
class LoyaltyPolicy {                                   // thuộc module loyalty, team Marketing sở hữu

    /** Giá trị tính điểm: hàng sau giảm giá, không gồm phí ship. */
    BigDecimal pointBase(Order order) {
        return order.getSubtotal().subtract(order.getDiscount());
    }
}
```

Code trông có vẻ "lặp lại" phép trừ `subtotal - discount`. Đó là lặp có chủ đích: Marketing đổi chính sách thì chỉ sửa `LoyaltyPolicy`, không đụng tới tiền hoàn.

### Bước 4: Đảo chiều phụ thuộc vào hạ tầng (DIP)

Logic nghiệp vụ tự định nghĩa thứ nó cần, bằng ngôn ngữ của nghiệp vụ. Phần hạ tầng implement interface đó:

```java
// package com.shop.order.application: lõi nghiệp vụ định nghĩa "cổng" (port)
public interface PaymentGateway {
    RefundResult refund(String paymentRef, BigDecimal amount);
}

// package com.shop.order.infrastructure: chi tiết của VNPay nằm gọn ở đây
@Component
@RequiredArgsConstructor
class VnpayPaymentGateway implements PaymentGateway {

    private final VnpayClient client;

    @Override
    public RefundResult refund(String paymentRef, BigDecimal amount) {
        var response = client.refund(new VnpayRefundRequest(paymentRef, amount.longValueExact(), ...));
        return response.isSuccess() ? RefundResult.ok(response.txnRef()) : RefundResult.failed(response.message());
    }
}
```

Chiều phụ thuộc trong code giờ ngược với chiều gọi lúc chạy: `CancelOrderService` gọi xuống VNPay, nhưng **code** của nó chỉ biết `PaymentGateway`, còn `VnpayPaymentGateway` mới là bên phụ thuộc vào interface. Có thêm MoMo thì thêm một implementation, kết hợp Strategy như bài 52.

### Layered hay hexagonal?

```
Layered (theo tầng kỹ thuật)              Hexagonal (ports & adapters)

  controller                               adapter vào: REST controller, Kafka listener, job
      │                                                   │
      ▼                                                   ▼
  service ──────► VnpayClient,             ┌──────────────────────────────────┐
      │           JavaMailSender           │  application (use case) + domain │
      ▼                                    │  định nghĩa port: PaymentGateway │
  repository                               └──────────────────────────────────┘
                                                          ▲
  Service phụ thuộc XUỐNG hạ tầng                         │ implement
                                           adapter ra: JPA, VNPay, SMTP

                                           Mọi phụ thuộc hướng VÀO lõi nghiệp vụ
```

| | Layered | Hexagonal |
|---|---|---|
| Chiều phụ thuộc | Service phụ thuộc trực tiếp hạ tầng | Hạ tầng phụ thuộc vào interface của lõi |
| Chi phí | Ít class, ít mapping, viết nhanh | Thêm interface, thêm mapping giữa các tầng |
| Hợp với | CRUD là chính, ít tích hợp bên ngoài | Nghiệp vụ phức tạp, nhiều tích hợp, cần test lõi không cần hạ tầng, sống lâu năm |

Với phần lớn dự án Spring Boot, cách thực tế là **"hexagonal vừa đủ"**: chia package theo tính năng (`order`, `loyalty`, `invoice`), trong mỗi tính năng vẫn có các tầng quen thuộc, và chỉ áp dụng DIP ở **ranh giới với hệ thống bên ngoài** (cổng thanh toán, email, SMS, API đối tác). Repository của Spring Data vốn đã là interface, không cần bọc thêm một lớp nữa.

---

## 4. Code sau khi sửa

Cấu trúc package sau khoảng 3 tuần, gồm khoảng 9 PR nhỏ:

```
com.shop
├── order
│   ├── api/              OrderController, CancelOrderRequest
│   ├── application/      PlaceOrderService, CancelOrderService, RefundProcessor, OrderQueryService
│   │                     PaymentGateway (port)
│   ├── domain/           Order, OrderItem, OrderStatus, Refund, OrderRepository, RefundRepository
│   └── infrastructure/   VnpayPaymentGateway, MomoPaymentGateway
├── loyalty               LoyaltyService, LoyaltyPolicy, OrderPaidListener
└── invoice               InvoiceService, InvoicePdfRenderer
```

Luồng hủy đơn. Theo bài 63, không gọi API cổng thanh toán bên trong transaction: transaction chỉ ghi lệnh hoàn tiền, việc gọi VNPay chạy sau khi đã commit.

```java
@Service
@RequiredArgsConstructor
public class CancelOrderService {

    private final OrderRepository orderRepo;
    private final RefundRepository refundRepo;

    @Transactional
    public void cancel(Long orderId, String reason) {
        Order order = orderRepo.findById(orderId)
                .orElseThrow(() -> new OrderNotFoundException(orderId));
        order.cancel(reason);                                          // entity tự kiểm tra trạng thái hợp lệ
        refundRepo.save(Refund.pending(order.getId(), order.getPaymentRef(), order.paidAmount()));
    }
}

@Service
@RequiredArgsConstructor
public class RefundProcessor {

    private final RefundRepository refundRepo;
    private final PaymentGateway paymentGateway;                       // ✓ không biết VNPay là gì

    @Scheduled(fixedDelay = 30_000)
    public void processPending() {
        for (Refund refund : refundRepo.findTop100ByStatusOrderByIdAsc(RefundStatus.PENDING)) {
            RefundResult result = paymentGateway.refund(refund.getPaymentRef(), refund.getAmount());
            refund.complete(result);
            refundRepo.save(refund);
        }
    }
}
```

Chạy nhiều instance thì job này cần khóa để không xử lý trùng (bài 37). Gọi cổng thanh toán lỗi giữa chừng thì cần idempotency key để retry không hoàn tiền 2 lần (bài 22).

### Kiểm chứng: test đúng chỗ đã gây lỗi, và chặn kiến trúc bị phá lại

Test cho đúng bug ban đầu giờ chỉ là unit test vài dòng, không cần mock nào:

```java
class OrderAmountTest {

    Order order = OrderFixture.with(subtotal("500000"), discount("50000"), shippingFee("30000"));

    @Test
    void tienHoan_gomPhiShip() {
        assertThat(order.paidAmount()).isEqualByComparingTo("480000");
    }

    @Test
    void giaTriTinhDiem_khongGomPhiShip() {
        assertThat(new LoyaltyPolicy().pointBase(order)).isEqualByComparingTo("450000");
    }
}
```

Luật ArchUnit để lõi nghiệp vụ không bị kéo phụ thuộc vào hạ tầng nữa:

```java
@AnalyzeClasses(packages = "com.shop")
class ArchitectureTest {

    @ArchTest
    static final ArchRule loiNghiepVu_khongPhuThuocHaTang =
            noClasses().that().resideInAnyPackage("..application..", "..domain..")
                    .should().dependOnClassesThat()
                    .resideInAnyPackage("..infrastructure..", "..api..");
}
```

Số liệu trước và sau, đo trong khoảng 2 tháng:

| | Trước | Sau |
|---|---|---|
| Class lớn nhất trong module order | khoảng 3.100 dòng | khoảng 400 dòng |
| Số dependency lớn nhất trong một constructor | 23 | 6 |
| Test bị `@Disabled` | khoảng 40% | 0 |
| Conflict khi merge trên file order mỗi tháng | khoảng 4–5 lần | gần như không còn |

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"SOLID là gì? Bạn áp dụng nó thế nào trong dự án?"*

> "SOLID là 5 nguyên tắc thiết kế. S là Single Responsibility: một class chỉ chịu trách nhiệm với một nhóm người yêu cầu thay đổi. O là Open/Closed: thêm tính năng bằng cách thêm code, không sửa code đang chạy. L là Liskov: class con thay được class cha mà không làm sai hành vi. I là Interface Segregation: interface nhỏ, không ép class implement method nó không dùng. D là Dependency Inversion: nghiệp vụ phụ thuộc vào interface, hạ tầng implement interface đó.
>
> Hai chữ em dùng nhiều nhất là S và D. Dự án trước có một `OrderService` khoảng 3.000 dòng, 23 dependency. Có lần team Marketing yêu cầu đổi cách tính điểm, bạn dev sửa một method tính 'giá trị đơn' dùng chung, và làm hoàn tiền thiếu phí ship cho hơn 300 đơn hủy. Nguyên nhân là hai khái niệm khác nhau, tiền khách đã trả và giá trị tính điểm, bị gộp vào một method chỉ vì lúc đó công thức giống nhau.
>
> Em tách service theo team sở hữu nghiệp vụ: đặt hàng, hủy và hoàn tiền, điểm thưởng, hóa đơn. Trước khi tách, em viết integration test khóa các luồng chính. Em giữ `OrderService` làm facade chuyển tiếp để mỗi PR chỉ chuyển một nhóm method. Phần gọi cổng thanh toán em đưa ra sau interface `PaymentGateway`, nên test luồng hủy đơn không cần biết VNPay. Em cũng lưu ý là tách class có thể làm `@Transactional` trước đây không có tác dụng giờ bắt đầu chạy, nên phải rà kỹ từng chỗ."

---

## 6. Câu hỏi đào sâu

**"Tách ra nhiều class nhỏ thì có bị quá nhiều class, khó lần theo luồng không?"**

> Có, nếu tách sai tiêu chí. Tách theo **use case hoặc theo nhóm nghiệp vụ** thì mỗi class vẫn đủ lớn để đọc là hiểu một luồng. Tách theo kiểu "mỗi method một class", hay mỗi service đều kèm một interface `XxxService` và một `XxxServiceImpl` duy nhất, thì mới sinh ra mê cung.
>
> Dấu hiệu tách quá tay: class chỉ chuyển tiếp lời gọi mà không có logic gì, hoặc sửa một tính năng nhỏ phải mở 6 file ở 6 package. Mục tiêu là một thay đổi nghiệp vụ chỉ chạm vào **một chỗ**, chứ không phải class càng nhỏ càng tốt.

**"Interface chỉ có một implementation thì có nên tạo không?"**

> Spring không cần interface để tạo proxy, vì Spring Boot mặc định dùng CGLIB proxy theo class. Nên lý do "để Spring inject được" là không đúng.
>
> Em chỉ tạo interface khi nó đánh dấu một **ranh giới**: giữa nghiệp vụ và hệ thống bên ngoài (`PaymentGateway`), khi có hoặc sắp có nhiều implementation (Strategy), hoặc khi là API công khai giữa các module. Còn `OrderQueryService` chỉ dùng trong module order thì để class là đủ. Lúc cần interface thì IDE tách ra trong vài giây.

**"Làm sao refactor một class lớn đang chạy production mà không gây sự cố?"**

> Em theo thứ tự này. Một là khóa hành vi bằng test ở mức kết quả nghiệp vụ, không mock từng lần gọi nội bộ. Hai là tách từng nhóm nhỏ, giữ facade để chỗ gọi không phải đổi cùng lúc. Ba là mỗi PR chỉ **di chuyển** code, không vừa di chuyển vừa sửa logic, để reviewer chỉ cần kiểm tra là code được chuyển nguyên vẹn. Bốn là rà các annotation dựa trên proxy (`@Transactional`, `@Async`, `@Cacheable`), vì hành vi của chúng đổi khi lời gọi chuyển từ nội bộ sang qua bean khác.
>
> Với logic tính tiền rủi ro cao, có thể chạy song song: tính bằng cả code cũ lẫn code mới, chỉ dùng kết quả cũ, rồi log lại những chỗ lệch. Chạy vài ngày không có dòng lệch nào thì mới chuyển hẳn sang code mới.

---

## 7. Ghi nhớ nhanh

- **SRP** = một class chịu trách nhiệm với **một nhóm người yêu cầu thay đổi**, không phải "class ngắn" hay "làm một việc".
- **Trùng lặp ngẫu nhiên**: hai đoạn code giống nhau nhưng đổi vì hai lý do khác nhau thì **để riêng**. Gộp lại là nối hai team bằng một sợi dây vô hình.
- **DIP**: nghiệp vụ định nghĩa interface (`PaymentGateway`), hạ tầng implement. Test nghiệp vụ không cần biết VNPay.
- Tách service an toàn: **test khóa hành vi → facade chuyển tiếp → mỗi PR chuyển một nhóm → chỉ di chuyển, không sửa logic**. Không viết lại từ đầu.
- Tách class có thể **đổi hành vi `@Transactional`** (từ gọi nội bộ thành gọi qua proxy). Rà kỹ trước mỗi lần tách.
- Layered hay hexagonal: mặc định **chia package theo tính năng + DIP ở ranh giới hệ thống ngoài**. Dùng ArchUnit để giữ ranh giới.
