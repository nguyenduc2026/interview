---
title: "Có @Transactional mà lỗi vẫn không rollback"
number: 8
read_time: 10
frequency: 5
level: Mid
description: "Gọi nội bộ, method private, checked exception, tự nuốt exception: 4 lý do `@Transactional` im lặng không chạy, và cách sửa từng cái."
tags:
  - spring
  - transaction
  - aop
  - jpa
---

# Bài 08: Có `@Transactional` mà lỗi vẫn không rollback

> **Phần 2: Spring Boot** · Thời gian đọc: ~10 phút · Stack: Java 21, Spring Boot 3.x, Spring Data JPA, PostgreSQL
>
> **Sau bài này bạn trả lời được:** `@Transactional` hoạt động thế nào? Khi nào nó "im lặng" không chạy? `REQUIRED` khác `REQUIRES_NEW` ra sao?

---

## 1. Bối cảnh

Module đặt hàng có flow 3 bước:

1. Tạo đơn hàng
2. Trừ tồn kho
3. Trừ tiền trong ví

Code đã có `@Transactional`, test ở local chạy bình thường. Một tuần sau lên production thì nhận được ticket:

> "Khách bị báo **không đủ tiền**, nhưng đơn hàng vẫn được tạo và **tồn kho vẫn bị trừ**."

Mở database ra kiểm tra thì đúng là có đơn hàng ở trạng thái `PENDING`, tồn kho bị trừ, còn ví không đổi. Tức là lỗi xảy ra ở bước 3 nhưng bước 1 và 2 **không rollback**.

Code lúc đó trông như thế này:

```java
@Service
@RequiredArgsConstructor
public class OrderService {

    private final OrderRepository orderRepo;
    private final ProductRepository productRepo;
    private final WalletRepository walletRepo;

    // Controller gọi method này
    public OrderResponse placeOrder(PlaceOrderRequest req) {
        validate(req);
        Order order = createOrderAndPay(req);   // <-- gọi nội bộ
        return OrderResponse.from(order);
    }

    @Transactional
    public Order createOrderAndPay(PlaceOrderRequest req) {
        Order order = orderRepo.save(Order.pending(req.userId(), req.productId(), req.quantity()));

        Product product = productRepo.findById(req.productId()).orElseThrow();
        product.decreaseStock(req.quantity());

        Wallet wallet = walletRepo.findByUserId(req.userId()).orElseThrow();
        wallet.withdraw(order.totalAmount());   // ném InsufficientBalanceException

        return order;
    }
}
```

```java
public record PlaceOrderRequest(Long userId, Long productId, int quantity) {}
```

Nhìn qua thì không thấy gì sai: method có `@Transactional`, gặp lỗi thì phải rollback chứ?

Vấn đề là đoạn code này dính **2 cái bẫy cùng lúc**. Ta đi qua từng cái, và thêm 2 bẫy khác hay gặp.

---

## 2. Vì sao xảy ra: `@Transactional` chỉ là một cái proxy

Đây là điều quan trọng nhất trong bài, hiểu được nó thì mọi bẫy phía sau đều tự giải thích được.

Spring **không sửa code của bạn**. Khi thấy bean có `@Transactional`, Spring tạo ra một **proxy** bọc ngoài bean thật. Bean khác inject `OrderService` thực chất là nhận được proxy này.

Viết đơn giản hóa thì proxy trông như sau:

```java
// Spring tự sinh ra lúc runtime (CGLIB), ở đây viết lại cho dễ hình dung
class OrderService$$SpringCGLIB extends OrderService {

    private final OrderService target;           // bean thật
    private final PlatformTransactionManager tx;

    @Override
    public Order createOrderAndPay(PlaceOrderRequest req) {
        TransactionStatus status = tx.getTransaction(...);   // BEGIN
        try {
            Order result = target.createOrderAndPay(req);    // gọi code thật
            tx.commit(status);                               // COMMIT
            return result;
        } catch (RuntimeException | Error e) {
            tx.rollback(status);                             // ROLLBACK
            throw e;
        }
        // Checked exception: mặc định COMMIT (xem bẫy số 2)
    }
}
```

Luồng gọi thực tế:

```
Controller ──► [Proxy] ──► OrderService (bean thật)
                 ▲
       transaction được mở ở ĐÂY
```

Từ đây rút ra quy tắc: **transaction chỉ được mở khi lời gọi đi qua proxy.**

---

## 3. Bốn cái bẫy

### Bẫy 1: Gọi nội bộ trong cùng class (self-invocation)

```java
public OrderResponse placeOrder(PlaceOrderRequest req) {
    Order order = createOrderAndPay(req);   // thực chất là this.createOrderAndPay(req)
    ...
}
```

Controller gọi `placeOrder()` qua proxy. Nhưng `placeOrder()` **không có** `@Transactional`, nên proxy chỉ chuyển tiếp lời gọi sang bean thật.

Bên trong bean thật, `this` là **bean thật chứ không phải proxy**. Vì vậy `this.createOrderAndPay()` đi thẳng vào code, không qua proxy nào, và không có transaction nào được mở.

```
Controller ──► [Proxy].placeOrder()        (không có @Transactional, chỉ chuyển tiếp)
                  └──► bean.placeOrder()
                          └──► this.createOrderAndPay()   ✗ không qua proxy → KHÔNG có transaction
```

Kết quả: mỗi lệnh `save()` chạy trong transaction riêng của Spring Data, commit ngay lập tức. Đến khi trừ tiền thất bại thì đơn hàng đã nằm trong database từ trước.

**Cách sửa (ưu tiên từ trên xuống):**

**Cách A: Tách sang bean khác (nên dùng)**

```java
@Service
@RequiredArgsConstructor
public class OrderService {
    private final OrderPaymentService paymentService;

    public OrderResponse placeOrder(PlaceOrderRequest req) {
        validate(req);
        Order order = paymentService.createOrderAndPay(req);   // ✓ đi qua proxy
        return OrderResponse.from(order);
    }
}

@Service
@RequiredArgsConstructor
public class OrderPaymentService {
    @Transactional
    public Order createOrderAndPay(PlaceOrderRequest req) { ... }
}
```

**Cách B: Đặt `@Transactional` ở method mà bên ngoài gọi vào**

Dùng được nếu `validate()` nhẹ, không gọi API ngoài, và bạn chấp nhận transaction bao luôn cả phần validate.

**Cách C: Dùng `TransactionTemplate` khi cần kiểm soát chính xác phạm vi transaction**

```java
private final TransactionTemplate txTemplate;

public OrderResponse placeOrder(PlaceOrderRequest req) {
    validate(req);                                   // chạy ngoài transaction
    Order order = txTemplate.execute(status -> {     // chỉ đoạn này nằm trong transaction
        ...
        return saved;
    });
    return OrderResponse.from(order);
}
```

> Cách self-inject (`@Lazy OrderService self` rồi gọi `self.createOrderAndPay()`) cũng chạy được, nhưng làm code khó đọc và che đi vấn đề thiết kế. Khi phỏng vấn có thể nhắc tới, nhưng đừng đưa ra làm giải pháp chính.

---

### Bẫy 2: Checked exception thì mặc định COMMIT

Giả sử đã sửa xong bẫy 1, transaction đã được mở. Lỗi vẫn còn, vì exception được khai báo như sau:

```java
public class InsufficientBalanceException extends Exception { ... }   // checked exception
```

**Quy tắc mặc định của Spring:**

| Loại exception | Mặc định |
|---|---|
| `RuntimeException` và các lớp con | ROLLBACK |
| `Error` | ROLLBACK |
| Checked exception (`extends Exception`) | **COMMIT** |

Lý do: Spring theo quan điểm của EJB, coi checked exception là "kết quả nghiệp vụ có chủ đích" chứ không phải lỗi hệ thống.

**Cách sửa:**

```java
// Cách 1: chuyển exception nghiệp vụ thành unchecked (phổ biến nhất trong dự án Spring)
public class InsufficientBalanceException extends RuntimeException { ... }

// Cách 2: khai báo rõ là cần rollback
@Transactional(rollbackFor = Exception.class)
public Order createOrderAndPay(...) throws InsufficientBalanceException { ... }
```

> Nhiều team đặt quy ước: mọi exception nghiệp vụ đều kế thừa một lớp `BusinessException extends RuntimeException`. Vừa không dính bẫy này, vừa xử lý tập trung được ở `@RestControllerAdvice` (bài 15).

---

### Bẫy 3: Tự bắt exception rồi "nuốt" luôn

```java
@Transactional
public Order createOrderAndPay(PlaceOrderRequest req) {
    Order order = orderRepo.save(...);
    product.decreaseStock(...);
    try {
        wallet.withdraw(order.totalAmount());
    } catch (InsufficientBalanceException e) {
        log.warn("Không đủ tiền: {}", e.getMessage());
        order.markFailed();     // tưởng như vậy là xử lý xong
    }
    return order;
}
```

Exception không thoát ra khỏi method, nên proxy không biết có lỗi và **commit** mọi thứ, kể cả phần tồn kho đã bị trừ.

**Cách sửa:** hoặc ném lại exception, hoặc đánh dấu rollback thủ công:

```java
} catch (InsufficientBalanceException e) {
    TransactionAspectSupport.currentTransactionStatus().setRollbackOnly();
    throw e;   // hoặc trả về kết quả thất bại, tùy flow
}
```

---

### Bẫy 4: `@Transactional` trên method `private`

```java
@Transactional
private void deductStock(...) { ... }   // ✗ không có tác dụng
```

Proxy CGLIB hoạt động bằng cách **override** method, mà method `private` thì không override được. Từ Spring 6, method `protected` và package-private đã được hỗ trợ khi dùng proxy dạng class. Còn `private` thì vẫn **không bao giờ** được hỗ trợ. Thêm nữa, method private chỉ có thể gọi qua `this`, nên dù sao cũng sẽ dính bẫy 1.

---

## 4. Code sau khi sửa

```java
@Service
@RequiredArgsConstructor
public class OrderService {

    private final OrderPaymentService paymentService;

    public OrderResponse placeOrder(PlaceOrderRequest req) {
        validate(req);
        return OrderResponse.from(paymentService.createOrderAndPay(req));
    }
}

@Service
@RequiredArgsConstructor
public class OrderPaymentService {

    private final OrderRepository orderRepo;
    private final ProductRepository productRepo;
    private final WalletRepository walletRepo;

    @Transactional
    public Order createOrderAndPay(PlaceOrderRequest req) {
        Order order = orderRepo.save(Order.pending(req.userId(), req.productId(), req.quantity()));
        productRepo.findById(req.productId()).orElseThrow().decreaseStock(req.quantity());
        walletRepo.findByUserId(req.userId()).orElseThrow().withdraw(order.totalAmount());
        return order;
    }
}

public class InsufficientBalanceException extends BusinessException { ... }   // BusinessException extends RuntimeException
```

### Kiểm chứng bằng log, đừng đoán

Thêm vào `application.yml`:

```yaml
logging:
  level:
    org.springframework.orm.jpa.JpaTransactionManager: DEBUG
```

Code **trước** khi sửa: mỗi lệnh `save()` mở một transaction riêng.

```
Creating new transaction with name [...SimpleJpaRepository.save]
Committing JPA transaction ...
Creating new transaction with name [...SimpleJpaRepository.save]
Committing JPA transaction ...
```

Code **sau** khi sửa: chỉ có một transaction, và rollback khi lỗi.

```
Creating new transaction with name [...OrderPaymentService.createOrderAndPay]
Participating in existing transaction
Participating in existing transaction
Initiating transaction rollback
Rolling back JPA transaction ...
```

Viết thêm một integration test để bug này không quay lại:

```java
@SpringBootTest
class OrderPaymentServiceTest {

    @Autowired OrderService orderService;
    @Autowired OrderRepository orderRepo;
    @Autowired ProductRepository productRepo;

    @Test
    void khongDuTien_thiKhongTaoDon_vaKhongTruKho() {
        var req = new PlaceOrderRequest(USER_POOR, PRODUCT_ID, 1);
        int stockBefore = productRepo.findById(PRODUCT_ID).orElseThrow().getStock();

        assertThatThrownBy(() -> orderService.placeOrder(req))
            .isInstanceOf(InsufficientBalanceException.class);

        assertThat(orderRepo.countByUserId(USER_POOR)).isZero();
        assertThat(productRepo.findById(PRODUCT_ID).orElseThrow().getStock()).isEqualTo(stockBefore);
    }
}
```

> Đừng đặt `@Transactional` lên class test này. Nếu đặt, test sẽ chạy trong một transaction bao ngoài, và bẫy self-invocation sẽ **không lộ ra** trong test.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"`@Transactional` hoạt động thế nào? Khi nào nó không có tác dụng?"*

> "`@Transactional` hoạt động dựa trên AOP proxy. Spring tạo proxy bọc ngoài bean: proxy mở transaction trước khi gọi method thật, commit nếu chạy xong bình thường, rollback nếu gặp `RuntimeException` hoặc `Error`.
>
> Vì cơ chế là proxy nên có mấy trường hợp nó không có tác dụng. Thứ nhất là gọi nội bộ trong cùng class, vì `this` là bean thật, không đi qua proxy. Thứ hai là method `private`, vì proxy không override được. Thứ ba là checked exception, mặc định Spring sẽ commit, trừ khi khai báo `rollbackFor`. Thứ tư là khi tự catch exception mà không ném lại.
>
> Em từng gặp lỗi đơn hàng không rollback khi trừ tiền thất bại, nguyên nhân là self-invocation. Em xử lý bằng cách tách phần cần transaction sang một service riêng, rồi viết integration test để kiểm tra việc rollback."

Có một ví dụ thật ở cuối câu trả lời giúp bạn khác hẳn những ứng viên chỉ học thuộc lý thuyết.

---

## 6. Câu hỏi đào sâu

**"Method A có `@Transactional` gọi method B (ở bean khác) cũng có `@Transactional`. B ném exception, A bắt lại và không ném tiếp. Chuyện gì xảy ra?"**

> Mặc định propagation là `REQUIRED`, nên B tham gia vào transaction của A. Khi B ném exception, proxy của B đánh dấu transaction chung là **rollback-only**. A bắt exception và chạy tiếp đến lúc commit, nhưng Spring phát hiện cờ rollback-only, rollback toàn bộ và ném ra `UnexpectedRollbackException: Transaction silently rolled back because it has been marked as rollback-only`.
>
> Nếu B là việc độc lập, ví dụ ghi audit log, thì dùng `@Transactional(propagation = Propagation.REQUIRES_NEW)` để B chạy trong transaction riêng, lỗi của B không kéo A theo.

**"`REQUIRED` khác `REQUIRES_NEW` thế nào? Khi nào dùng `REQUIRES_NEW`?"**

> `REQUIRED`: đã có transaction thì tham gia vào, chưa có thì tạo mới. `REQUIRES_NEW`: luôn tạo transaction mới và tạm dừng transaction hiện tại.
>
> Dùng `REQUIRES_NEW` cho những việc phải được lưu lại dù flow chính thất bại, như audit log hay ghi lại lịch sử gọi API thanh toán. Lưu ý là mỗi transaction cần **thêm một connection** từ pool, lạm dụng sẽ dễ làm cạn pool khi tải cao.

**"`@Transactional(readOnly = true)` có tác dụng gì thật không?"**

> Có. Với Hibernate, nó chuyển flush mode sang `MANUAL` và bỏ qua dirty checking, nên Hibernate không phải giữ snapshot của entity. Truy vấn đọc nhiều dữ liệu sẽ tốn ít bộ nhớ và CPU hơn. Nó cũng gợi ý cho driver JDBC là connection chỉ đọc, và có thể dùng để route query sang read replica.

---

## 7. Ghi nhớ nhanh

- `@Transactional` = **proxy**. Lời gọi không đi qua proxy thì không có transaction.
- **4 bẫy:** gọi nội bộ (`this.method()`), method `private`, checked exception (mặc định commit), tự catch rồi nuốt exception.
- Cách sửa self-invocation tốt nhất: **tách sang bean khác**, hoặc dùng `TransactionTemplate`.
- Gặp `UnexpectedRollbackException` thì nghĩ ngay đến transaction bên trong đã đánh dấu rollback-only; việc độc lập thì dùng `REQUIRES_NEW`.
- Luôn **kiểm chứng bằng log** `JpaTransactionManager: DEBUG` và integration test **không** đặt `@Transactional` trên class test.
