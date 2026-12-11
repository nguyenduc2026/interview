---
title: "Nâng cấp Spring Boot xong, app không khởi động được vì circular dependency"
number: 12
read_time: 10
frequency: 3
level: Mid
description: "Vì sao field injection \"chịu được\" vòng phụ thuộc còn constructor injection thì không, vì sao `allow-circular-references` và `@Lazy` chỉ là băng dán, và 3 cách sửa thiết kế: lớp điều phối, event, tách phần dùng chung."
tags:
  - spring
  - dependency-injection
  - design
---

# Bài 12: Nâng cấp Spring Boot xong, app không khởi động được vì circular dependency

> **Phần 2: Spring Boot** · Thời gian đọc: ~10 phút · Stack: Java 21, Spring Boot 3.x, Lombok, ArchUnit
>
> **Sau bài này bạn trả lời được:** Circular dependency là gì, Spring xử lý nó ra sao? Vì sao nên dùng constructor injection? Gặp vòng phụ thuộc thì tách service thế nào?

---

## 1. Bối cảnh

Team nâng cấp một service cũ từ Spring Boot 2.5 lên 3.x. Sửa xong mấy chỗ `javax` sang `jakarta` thì app compile được, nhưng không khởi động được:

```
***************************
APPLICATION FAILED TO START
***************************

Description:

The dependencies of some of the beans in the application context form a cycle:

   paymentCallbackController defined in file [.../PaymentCallbackController.class]
┌─────┐
|  paymentService (field private com.shop.order.OrderService com.shop.payment.PaymentService.orderService)
↑     ↓
|  orderService (field private com.shop.payment.PaymentService com.shop.order.OrderService.paymentService)
└─────┘


Action:

Relying upon circular references is discouraged and they are prohibited by default. Update your
application to remove the dependency cycle between beans. As a last resort, it may be possible to
break the cycle automatically by setting spring.main.allow-circular-references to true.
```

Code này đã chạy 3 năm trên Spring Boot 2.5:

```java
@Service
public class OrderService {

    @Autowired private OrderRepository orderRepo;
    @Autowired private PaymentService paymentService;          // Order → Payment

    @Transactional
    public PaymentLink placeOrder(PlaceOrderRequest req) {
        Order order = orderRepo.save(Order.pending(req));
        return paymentService.createPayment(order);              // tạo link thanh toán
    }

    @Transactional
    public void markPaid(Long orderId, String transactionId) {
        orderRepo.findById(orderId).orElseThrow().markPaid(transactionId);
        // trừ kho, cộng điểm thành viên...
    }
}

@Service
public class PaymentService {

    @Autowired private PaymentRepository paymentRepo;
    @Autowired private OrderService orderService;              // Payment → Order

    public PaymentLink createPayment(Order order) { ... }

    @Transactional
    public void handleCallback(GatewayCallback cb) {           // cổng thanh toán gọi về
        Payment payment = paymentRepo.findByGatewayRef(cb.ref()).orElseThrow();
        payment.markSucceeded(cb.transactionId());
        orderService.markPaid(payment.getOrderId(), cb.transactionId());
    }
}
```

Một bạn thêm `spring.main.allow-circular-references: true` theo đúng gợi ý trong log, và app chạy lại. Đến lúc review, reviewer yêu cầu đổi field injection sang constructor injection (`@RequiredArgsConstructor` + `final`) theo chuẩn của team. Đổi xong thì app lại chết, **dù cờ vẫn đang bật**:

```
Action:

Despite circular references being allowed, the dependency cycle between beans could not be broken.
Update your application to remove the dependency cycle.
```

---

## 2. Vì sao xảy ra: tạo bean là 3 bước, và constructor là bước đầu tiên

Spring tạo một bean singleton theo 3 bước:

```
1. Instantiate   gọi constructor            → có object "trần"
2. Populate      inject field / setter      → điền dependency
3. Initialize    @PostConstruct, BeanPostProcessor (tạo proxy cho @Transactional, @Async...)
```

### Field injection: chạy được nhờ "bean làm dở"

Với field injection, object đã có sau bước 1, còn dependency thì đến bước 2 mới điền. Spring lợi dụng khoảng hở này: tạo xong object trần là nó đăng ký ngay một "tham chiếu sớm" (early reference) vào cache, để bean khác dùng tạm.

```
Tạo orderService
  ├─ 1. new OrderService()                → đăng ký early reference của orderService
  ├─ 2. cần paymentService → tạo paymentService
  │       ├─ 1. new PaymentService()
  │       ├─ 2. cần orderService → lấy early reference (bean mới làm DỞ) ✓
  │       └─ 3. xong paymentService
  └─ 3. xong orderService
```

Nhờ cơ chế này mà Spring Boot 2.5 vẫn chạy được, dù có vòng. Ba tầng cache trong `DefaultSingletonBeanRegistry` (`singletonObjects`, `earlySingletonObjects`, `singletonFactories`) chính là để phục vụ việc này.

**Từ Spring Boot 2.6**, `spring.main.allow-circular-references` mặc định là `false`: Boot tắt cơ chế early reference trên bean factory, nên vòng phụ thuộc bị báo lỗi ngay lúc khởi động thay vì lặng lẽ tồn tại.

### Constructor injection: không có khoảng hở nào

```
Tạo orderService
  └─ 1. new OrderService(paymentService)  → phải có paymentService TRƯỚC khi có object
          └─ tạo paymentService
                └─ 1. new PaymentService(orderService) → orderService chưa tồn tại,
                                                        chưa có cả object trần
                      ✗ BeanCurrentlyInCreationException:
                        Requested bean is currently in creation: Is there an unresolvable circular reference?
```

Không có object trần nào để đưa ra dùng tạm, nên bật cờ cũng vô ích. Spring không tự gỡ được vòng này, trừ khi bạn chủ động chèn `@Lazy` (xem mục 3). Đây không phải nhược điểm của constructor injection. Ngược lại, đây là ưu điểm: nó **lộ ra** một vấn đề thiết kế mà field injection đã giấu suốt 3 năm.

Vấn đề thiết kế đó là gì? `OrderService` và `PaymentService` đang làm việc của nhau. Không class nào đứng ở tầng thấp hơn class nào, và không thể hiểu hay test một class mà không kéo theo class kia.

Quy tắc rút ra: **vòng phụ thuộc là lỗi thiết kế, không phải lỗi cấu hình. Sửa lại chiều phụ thuộc, đừng tìm cờ để tắt nó.**

---

## 3. Các cách sửa

Trước khi sửa, hãy hỏi: mỗi bên **thực sự** cần gì từ bên kia?

- `OrderService` cần `PaymentService` để tạo link thanh toán khi đặt hàng.
- `PaymentService` cần `OrderService` để báo "đơn này đã thanh toán xong".

Hai nhu cầu này thuộc 2 luồng khác nhau, chỉ tình cờ nằm chung class. Đó là chỗ để cắt.

### Cách A: Tách một lớp điều phối đứng trên cả hai (nên thử trước)

Luồng "đặt hàng rồi tạo thanh toán" là một use case, không phải việc của riêng `OrderService`. Chuyển nó lên một service điều phối:

```
Trước:   OrderService ⇄ PaymentService                 (vòng)

Sau:     CheckoutService ──► OrderService
                │                 ▲
                └──► PaymentService ┘                 (một chiều, không còn vòng)
```

```java
@Service
@RequiredArgsConstructor
public class CheckoutService {

    private final OrderService orderService;
    private final PaymentService paymentService;

    @Transactional
    public PaymentLink checkout(PlaceOrderRequest req) {
        Order order = orderService.create(req);
        return paymentService.createPayment(order);
    }
}
```

`OrderService` không còn cần `PaymentService` nữa. Chỉ còn chiều Payment → Order, cho luồng callback.

### Cách B: Đảo chiều bằng event (khi hai module cần độc lập)

Nếu muốn module payment không biết gì về order (để sau này tách service, hoặc thêm thanh toán cho đơn hàng loại khác), thì `PaymentService` chỉ cần thông báo *"thanh toán X đã thành công"*. Ai quan tâm thì tự nghe:

```java
public record PaymentSucceededEvent(Long orderId, String transactionId) {}

@Service
@RequiredArgsConstructor
public class PaymentService {

    private final PaymentRepository paymentRepo;
    private final ApplicationEventPublisher events;            // ✓ không biết OrderService

    @Transactional
    public void handleCallback(GatewayCallback cb) {
        Payment payment = paymentRepo.findByGatewayRef(cb.ref()).orElseThrow();
        payment.markSucceeded(cb.transactionId());
        events.publishEvent(new PaymentSucceededEvent(payment.getOrderId(), cb.transactionId()));
    }
}

@Service
@RequiredArgsConstructor
public class OrderService {

    private final OrderRepository orderRepo;               // ✓ không biết PaymentService
    ...

    @EventListener
    @Transactional
    public void on(PaymentSucceededEvent e) {
        markPaid(e.orderId(), e.transactionId());
    }
}
```

> `@EventListener` mặc định chạy **đồng bộ**, trên cùng thread và trong cùng transaction với `handleCallback`. Nếu `markPaid` ném exception thì cả việc cập nhật payment cũng rollback, giống như gọi trực tiếp. Đổi sang `@TransactionalEventListener` hay `@Async` là đổi luôn ngữ nghĩa transaction (bài 34). Đừng đổi chỉ vì thấy "async nghe hay hơn".

Đánh đổi: luồng code khó lần theo hơn. Đọc `PaymentService` không thấy ai xử lý event, phải tìm theo tên class event.

### Cách C: Tách phần dùng chung xuống tầng dưới

Có khi vòng sinh ra vì cả hai cùng cần một đoạn logic nhỏ của nhau. Ví dụ `OrderService` gọi `PaymentService.calculateFee()`, còn `PaymentService` gọi `OrderService.calculateTotal()`. Lúc đó, tách phần logic đó thành một bean riêng ở tầng thấp hơn, như `PricingService`, để cả hai cùng phụ thuộc vào nó.

### Băng dán: `@Lazy` và `allow-circular-references`

```java
@Service
public class PaymentService {
    private final OrderService orderService;

    public PaymentService(@Lazy OrderService orderService) {   // inject một proxy, gọi lần đầu mới tìm bean thật
        this.orderService = orderService;
    }
}
```

> Cả hai đều làm app khởi động được, nhưng vòng phụ thuộc vẫn còn nguyên. Ngoài ra còn mấy cái bẫy:
>
> - **`allow-circular-references`** không cứu được constructor injection. Với field injection thì bean nhận về có thể là bản "làm dở", chưa chạy `@PostConstruct`. Nếu bean bị bọc proxy theo kiểu không hỗ trợ early reference (ví dụ `@Async`), Spring báo lỗi: `Bean with name 'orderService' has been injected into other beans [paymentService] in its raw version as part of a circular reference, but has eventually been wrapped`.
> - **`@Lazy` với Lombok:** `@RequiredArgsConstructor` mặc định **không** chép `@Lazy` từ field xuống tham số constructor. Muốn chép thì phải cấu hình `lombok.copyableAnnotations += org.springframework.context.annotation.Lazy` trong `lombok.config`. Không biết điều này thì sẽ thấy `@Lazy` "không có tác dụng".
>
> Chỉ dùng tạm khi cần hotfix gấp, kèm một ticket để sửa thiết kế.

### Chọn cách nào

| Nguyên nhân vòng | Cách sửa |
|---|---|
| Một use case gọi qua nhiều service, và service này gọi ngược service kia | **A**: lớp điều phối (`CheckoutService`, facade) |
| Bên A chỉ cần **báo** cho bên B biết một việc đã xảy ra | **B**: event |
| Hai bên cùng dùng một đoạn logic nhỏ của nhau | **C**: tách logic chung xuống bean tầng dưới |
| Hotfix gấp, chưa kịp refactor | `@Lazy` tạm thời + ticket |

---

## 4. Code sau khi sửa

Dự án chọn cách A: luồng ngắn, dễ lần theo, và chưa có nhu cầu tách module.

```java
@Service
@RequiredArgsConstructor
public class CheckoutService {                     // tầng điều phối use case

    private final OrderService orderService;
    private final PaymentService paymentService;

    @Transactional
    public PaymentLink checkout(PlaceOrderRequest req) {
        Order order = orderService.create(req);
        return paymentService.createPayment(order);
    }
}

@Service
@RequiredArgsConstructor
public class OrderService {                        // ✓ không phụ thuộc PaymentService

    private final OrderRepository orderRepo;

    public Order create(PlaceOrderRequest req) {
        return orderRepo.save(Order.pending(req));
    }

    @Transactional
    public void markPaid(Long orderId, String transactionId) {
        orderRepo.findById(orderId).orElseThrow().markPaid(transactionId);
    }
}

@Service
@RequiredArgsConstructor
public class PaymentService {                      // chỉ một chiều: Payment → Order

    private final PaymentRepository paymentRepo;
    private final OrderService orderService;

    public PaymentLink createPayment(Order order) { ... }   // tạo bản ghi PENDING + ký link, không gọi ra ngoài

    @Transactional
    public void handleCallback(GatewayCallback cb) {
        Payment payment = paymentRepo.findByGatewayRef(cb.ref()).orElseThrow();
        payment.markSucceeded(cb.transactionId());
        orderService.markPaid(payment.getOrderId(), cb.transactionId());
    }
}
```

```yaml
spring:
  main:
    allow-circular-references: false    # mặc định đã là false; xóa dòng "true" thêm lúc hotfix
```

### Kiểm chứng: app khởi động, và CI chặn vòng mới

App khởi động bình thường:

```
INFO  com.shop.ShopApplication : Started ShopApplication in 6.8 seconds (process running for 7.4)
```

Chặn tái phát ở 2 tầng. Tầng bean thì dùng test mặc định mà Spring Initializr sinh sẵn: đừng xóa nó, vì nó tạo đủ context, có vòng là đỏ.

```java
@SpringBootTest
class ShopApplicationTests {
    @Test
    void contextLoads() { }
}
```

Tầng package thì dùng ArchUnit. Vòng giữa các bean thường bắt đầu từ vòng giữa các package (`order` gọi `payment`, `payment` gọi ngược `order`), và luật này bắt được ngay cả khi chưa thành vòng bean:

```java
@AnalyzeClasses(packages = "com.shop")
class ArchitectureTest {

    @ArchTest
    static final ArchRule khongCoVongGiuaCacModule =
            slices().matching("com.shop.(*)..").should().beFreeOfCycles();
}
```

Trước khi sửa, luật này báo vòng `order → payment → order`. Sau khi sửa thì chỉ còn `checkout → order`, `checkout → payment`, `payment → order`, và test xanh.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Circular dependency trong Spring là gì? Bạn xử lý nó thế nào?"*

> "Circular dependency là khi bean A cần bean B, và B lại cần A, trực tiếp hoặc qua nhiều bean trung gian. Với field hoặc setter injection, Spring có thể gỡ vòng: nó tạo object A trước, đưa một early reference của A, tức là bản A chưa inject xong, cho B dùng tạm. Với constructor injection thì Spring không tự gỡ được, vì muốn có object A thì phải có B trước. Từ Spring Boot 2.6, vòng phụ thuộc bị chặn mặc định kể cả với field injection.
>
> Em coi vòng phụ thuộc là lỗi thiết kế nên không sửa bằng `allow-circular-references` hay `@Lazy`, trừ lúc hotfix. Em xem mỗi bên thực sự cần gì từ bên kia. Nếu đó là một use case gọi qua nhiều service thì em tách ra một lớp điều phối ở trên. Nếu một bên chỉ cần báo cho bên kia thì em dùng event. Còn nếu cả hai dùng chung một đoạn logic thì em tách logic đó xuống một bean ở tầng dưới.
>
> Ở dự án trước, lúc nâng cấp từ Boot 2.5 lên 3, app không khởi động được vì `OrderService` và `PaymentService` gọi qua lại nhau. Em chuyển luồng đặt hàng lên một `CheckoutService` để chỉ còn chiều Payment gọi Order, đổi toàn bộ sang constructor injection, rồi thêm luật ArchUnit cấm vòng giữa các package để CI chặn từ sớm."

---

## 6. Câu hỏi đào sâu

**"Vì sao nên dùng constructor injection thay vì `@Autowired` trên field?"**

> Có 4 lý do. Dependency được khai báo `final`, nên object luôn ở trạng thái đầy đủ ngay sau khi tạo, không có lúc nào field còn `null`. Dependency hiện rõ trên chữ ký constructor: constructor 8 tham số là tín hiệu class đang làm quá nhiều việc. Unit test chỉ cần `new OrderService(mockRepo)`, không cần Spring hay reflection. Và vòng phụ thuộc lộ ra ngay lúc khởi động thay vì bị che đi.
>
> Từ Spring 4.3, class chỉ có một constructor thì không cần ghi `@Autowired`. Kết hợp với `@RequiredArgsConstructor` của Lombok thì code còn gọn hơn field injection.

**"Thêm interface `PaymentPort` giữa hai service thì có phá được vòng không?"**

> Tự nó thì không. Interface chỉ đổi **kiểu** của dependency. Lúc chạy, `OrderService` vẫn giữ tham chiếu tới object `PaymentService` và ngược lại, nên vòng giữa các bean vẫn còn y nguyên.
>
> Interface chỉ giúp khi đi kèm với việc **đổi chiều phụ thuộc** (Dependency Inversion). Ví dụ, module payment tự định nghĩa interface `PaymentResultHandler`, và module order implement nó. Như vậy, ở mức package thì chiều phụ thuộc đổi thành order → payment. Nhưng nếu `OrderService` vừa implement handler đó vừa vẫn gọi `PaymentService` thì vòng bean vẫn còn. Muốn hết vòng thì phải tách việc như cách A hoặc B.

**"Vòng qua 3 bean (A → B → C → A) thì phát hiện và sửa thế nào?"**

> Spring Boot vẫn in đủ cả vòng trong khung `┌─────┐`, nên dễ thấy là gồm những bean nào. Khó hơn là chọn chỗ cắt. Em tìm mũi tên "ngược tầng" trong vòng: chỗ một service tầng thấp, hay một service lõi, gọi lên service ở tầng use case. Thường chỉ cần đổi một mũi tên đó, bằng event hoặc bằng cách chuyển logic lên lớp điều phối, là cả vòng được gỡ. Vòng càng dài thì càng là dấu hiệu ranh giới giữa các module đang mờ, và luật ArchUnit `beFreeOfCycles()` giúp giữ ranh giới đó.

---

## 7. Ghi nhớ nhanh

- Tạo bean = **instantiate → populate → initialize**. Field injection gỡ vòng được nhờ **early reference** (bean làm dở). Constructor injection thì Spring **không tự gỡ** được (chỉ gỡ được nếu chèn `@Lazy`).
- **Từ Spring Boot 2.6**: `spring.main.allow-circular-references=false` mặc định. Bật lên vẫn không cứu được constructor injection.
- Vòng phụ thuộc là **lỗi thiết kế**. Sửa theo thứ tự: lớp điều phối → event → tách logic chung xuống tầng dưới.
- `@Lazy`/`allow-circular-references` chỉ là băng dán khi hotfix. Lombok cần `copyableAnnotations` thì `@Lazy` mới chép xuống constructor.
- Chặn tái phát: giữ test `contextLoads()`, thêm ArchUnit `slices().should().beFreeOfCycles()`.
