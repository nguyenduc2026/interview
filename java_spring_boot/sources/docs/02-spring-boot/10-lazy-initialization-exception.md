---
title: "Tắt Open Session in View xong, API văng LazyInitializationException"
number: 10
read_time: 11
frequency: 5
level: Mid
description: "Vì sao trả entity ra API lại phụ thuộc vào Open Session in View, những cách sửa nhanh nhưng sai (`EAGER`, `enable_lazy_load_no_trans`, `@Transactional` ở controller), và cách đúng: load đủ trong service rồi trả DTO."
tags:
  - spring
  - jpa
  - hibernate
  - api
---

# Bài 10: Tắt Open Session in View xong, API văng `LazyInitializationException`

> **Phần 2: Spring Boot** · Thời gian đọc: ~11 phút · Stack: Java 21, Spring Boot 3.x, Spring Data JPA (Hibernate 6), PostgreSQL
>
> **Sau bài này bạn trả lời được:** `LazyInitializationException` xảy ra khi nào? Open Session in View là gì, có nên bật không? Vì sao không nên trả entity thẳng ra API?

---

## 1. Bối cảnh

Sau vụ trang đơn hàng chạy 301 query ở bài 09, team quyết định tắt Open Session in View cho cả ứng dụng:

```yaml
spring:
  jpa:
    open-in-view: false
```

Test các trang admin thấy ổn nên deploy luôn. Sáng hôm sau, app mobile báo màn hình **Chi tiết đơn hàng** trắng trơn. Log đầy dòng này:

```
WARN  o.s.w.s.m.s.DefaultHandlerExceptionResolver : Resolved
  [org.springframework.http.converter.HttpMessageNotWritableException:
   Could not write JSON: could not initialize proxy [com.shop.customer.Customer#42] - no Session]
```

Code của API này đã chạy ổn hơn một năm:

```java
@RestController
@RequiredArgsConstructor
@RequestMapping("/api/orders")
public class OrderController {

    private final OrderService orderService;

    @GetMapping("/{id}")
    public Order getOrder(@PathVariable Long id) {        // trả thẳng entity ra JSON
        return orderService.getOrder(id);
    }
}

@Service
@RequiredArgsConstructor
public class OrderService {

    private final OrderRepository orderRepo;

    @Transactional(readOnly = true)
    public Order getOrder(Long id) {
        return orderRepo.findById(id)
                .orElseThrow(() -> new OrderNotFoundException(id));
    }
}
```

```java
@Entity
@Table(name = "orders")
@Getter
public class Order {
    @Id private Long id;
    private String code;
    private BigDecimal totalAmount;

    @ManyToOne(fetch = FetchType.LAZY)
    private Customer customer;

    @OneToMany(mappedBy = "order")
    private List<OrderItem> items = new ArrayList<>();
}

@Entity
@Getter
public class OrderItem {
    @Id private Long id;
    private int quantity;
    private BigDecimal unitPrice;

    @ManyToOne(fetch = FetchType.LAZY)
    @JsonIgnore                                 // thêm từ trước để tránh vòng lặp vô hạn khi serialize
    private Order order;

    @ManyToOne(fetch = FetchType.LAZY)
    private Product product;
}

@Entity
@Getter
@JsonIgnoreProperties({"hibernateLazyInitializer", "handler"})   // copy từ StackOverflow để Jackson không lỗi với proxy
public class Customer { ... }
```

Entity đã có sẵn 2 annotation Jackson để "vá" cho việc trả entity ra JSON. Đây là dấu hiệu đầu tiên cho thấy có gì đó không ổn.

Đổi lại `open-in-view: true` thì API chạy lại ngay. Vậy cái cờ đó thực sự làm gì?

---

## 2. Vì sao xảy ra: lazy chỉ load được khi Session còn mở

`Order` load từ DB lên thì các quan hệ `LAZY` chưa có dữ liệu thật:

- `customer` là một **proxy** do Hibernate sinh ra, bên trong chỉ biết `id = 42`.
- `items` là một `PersistentBag` chưa được khởi tạo.

Khi code gọi `order.getCustomer().getFullName()`, proxy sẽ nhờ **Session** (persistence context, tức `EntityManager`) chạy query. Proxy nào cũng giữ tham chiếu tới Session đã tạo ra nó. Nếu Session đó đã đóng thì Hibernate ném `LazyInitializationException`.

Câu hỏi là Session sống bao lâu. Với Spring, mặc định nó sống **bằng transaction**:

```
Request ─► Controller ─► [proxy @Transactional] OrderService.getOrder()
                              │  BEGIN, mở Session
                              │  select ... from orders where id=?
                              │  → customer = proxy, items = chưa load
                              │  COMMIT, ĐÓNG Session      ◄── hết đường load lazy
           Controller ◄───────┘  trả về Order
               │
               ▼
           Jackson serialize: gọi order.getCustomer().getFullName()
               └──► proxy cần Session → Session đã đóng → ✗ LazyInitializationException
```

Lưu ý: Jackson serialize **sau khi** method controller trả về, tức là sau khi transaction trong service đã commit từ lâu.

### Open Session in View làm gì

Spring Boot mặc định `spring.jpa.open-in-view=true`. Khi đó Spring đăng ký `OpenEntityManagerInViewInterceptor`, một interceptor mở `EntityManager` **ngay đầu request** và chỉ đóng nó **sau khi response đã ghi xong**:

```
Request ─► [OSIV: mở Session] ─► Controller ─► Service (BEGIN ... COMMIT) ─► Jackson ─► [OSIV: đóng Session]
           |◄─────────────────────────── Session sống suốt request ───────────────────────────►|
```

Transaction đã commit, nhưng Session thì vẫn mở, nên Jackson vẫn load lazy được. Mỗi lần load lazy lúc đó là một query chạy **ngoài transaction**. Bật log SQL lên cho API cũ thì thấy:

```sql
select ... from orders o1_0 where o1_0.id=?               -- trong service
select ... from customers c1_0 where c1_0.id=?            -- lúc Jackson serialize
select ... from order_items i1_0 where i1_0.order_id=?    -- lúc Jackson serialize
select ... from products p1_0 where p1_0.id=?             -- ×N, mỗi sản phẩm một câu
```

API này vốn đã có N+1 (bài 09), chỉ là nó nằm ở tầng serialize JSON nên không ai thấy. Tắt OSIV đi thì đống query đó không còn chỗ để chạy, và lỗi lộ ra.

Lúc khởi động, Spring Boot cũng đã cảnh báo về chuyện này:

```
WARN  JpaBaseConfiguration$JpaWebConfiguration : spring.jpa.open-in-view is enabled by default.
Therefore, database queries may be performed during view rendering.
Explicitly configure spring.jpa.open-in-view to disable this warning
```

Quy tắc rút ra: **mọi dữ liệu dùng bên ngoài service phải được load xong, và tốt nhất là đã chuyển sang DTO, trước khi transaction kết thúc.**

---

## 3. Các cách sửa

### Những cách sửa nhanh nhưng sai

Gặp lỗi này, người ta thường thử mấy cách dưới đây. Cách nào cũng làm lỗi biến mất, nhưng không cách nào nên giữ lại.

| Cách | Vì sao không nên |
|---|---|
| Bật lại `open-in-view: true` | N+1 vẫn nằm ẩn ở tầng view. Thêm nữa, với cấu hình mặc định của Spring, connection Hibernate đã lấy thường được giữ đến khi Session đóng, tức là đến **cuối request**. Request nào gọi thêm API ngoài sau khi query thì sẽ giữ connection trong lúc chờ, tải cao là cạn pool (bài 63) |
| Đổi quan hệ sang `EAGER` | Áp dụng cho **mọi** chỗ dùng entity, và vẫn N+1 khi query bằng JPQL (bài 09) |
| `hibernate.enable_lazy_load_no_trans: true` | Mỗi lần load lazy, Hibernate mở một Session **tạm** và một connection mới, chạy ngoài transaction. N+1 vẫn còn mà còn tệ hơn, và dữ liệu đọc được không nhất quán với nhau. Đây là anti-pattern |
| Đặt `@Transactional` lên method của controller | Không ăn thua: Jackson serialize **sau khi** method controller trả về, tức là sau khi transaction đã commit và Session đã đóng |
| Gọi `order.getItems().size()` trong service để "chạm" cho nó load | Chạy được, nhưng là mẹo ngầm: không ai đọc code hiểu dòng đó để làm gì, và nó vẫn N+1 nếu lồng nhiều cấp |

> Một số người dùng module Jackson cho Hibernate (`jackson-datatype-hibernate6`) để quan hệ chưa load được serialize thành `null`. Hết lỗi thật, nhưng frontend sẽ nhận `customer: null` mà không biết đó là "không có khách" hay "chưa load". Cách này che lỗi chứ không sửa lỗi.

### Cách A: Service trả DTO, load đủ trong transaction (nên dùng)

Hai thay đổi đi kèm nhau:

1. Query khai báo rõ màn hình này cần những gì (`@EntityGraph` hoặc `JOIN FETCH`, như bài 09).
2. Service map sang DTO **ngay trong transaction**, controller chỉ nhận DTO.

```java
// Trước
public Order getOrder(Long id) { ... }                    // ✗ entity rời khỏi service

// Sau
@Transactional(readOnly = true)
public OrderDetailResponse getOrder(Long id) {            // ✓ ra khỏi service là DTO
    Order order = orderRepo.findWithDetailsById(id)
            .orElseThrow(() -> new OrderNotFoundException(id));
    return OrderDetailResponse.from(order);
}
```

```java
public interface OrderRepository extends JpaRepository<Order, Long> {

    @EntityGraph(attributePaths = {"customer", "items", "items.product"})
    Optional<Order> findWithDetailsById(Long id);
}
```

Ở đây fetch collection `items` cùng lúc là an toàn, vì đây là màn hình chi tiết 1 đơn, không phân trang. Tất cả gom về 1 query.

Kể cả khi query quên fetch một quan hệ nào đó, việc map trong transaction vẫn chạy đúng: chỉ thêm vài query lazy, chứ không văng lỗi. Sau đó bạn thấy query thừa trong log rồi bổ sung `@EntityGraph`.

### Cách B: Query thẳng ra DTO (màn hình chỉ đọc, dữ liệu phẳng)

Cho màn hình danh sách hoặc báo cáo, tức là chỉ cần vài cột và không có danh sách lồng nhau:

```java
public record OrderSummary(Long id, String code, String customerName, BigDecimal totalAmount) {}

@Query("""
        select new com.shop.order.OrderSummary(o.id, o.code, c.fullName, o.totalAmount)
        from Order o join o.customer c
        where c.id = :customerId
        """)
List<OrderSummary> findSummaries(Long customerId);
```

Không có entity thì không có proxy, nên không thể có `LazyInitializationException`. Với dữ liệu lồng (đơn kèm danh sách sản phẩm) thì constructor expression không tạo được `List` bên trong, lúc đó quay về cách A.

### Các chỗ khác cũng gặp lỗi này

Cùng một nguyên nhân là entity rời khỏi Session của nó, chỉ là xuất hiện ở chỗ khác:

| Tình huống | Cách sửa |
|---|---|
| Truyền entity sang method `@Async` hoặc thread khác | Truyền **ID**, bên kia tự load lại trong transaction của nó |
| Lưu entity vào cache (Redis, Caffeine), lấy ra dùng ở request sau | Chỉ cache DTO, không cache entity |
| Method có `@Transactional` nhưng bị gọi nội bộ (bài 08) | Không có transaction nên không có Session lâu dài, tách sang bean khác |
| Test chạy được nhưng production lỗi | Class test có `@Transactional` (hoặc `@DataJpaTest`, mặc định cũng có transaction) giữ Session suốt test nên che mất lỗi |

---

## 4. Code sau khi sửa

```java
@RestController
@RequiredArgsConstructor
@RequestMapping("/api/orders")
public class OrderController {

    private final OrderService orderService;

    @GetMapping("/{id}")
    public OrderDetailResponse getOrder(@PathVariable Long id) {      // ✓ DTO, không phải entity
        return orderService.getOrder(id);
    }
}

@Service
@RequiredArgsConstructor
public class OrderService {

    private final OrderRepository orderRepo;

    @Transactional(readOnly = true)
    public OrderDetailResponse getOrder(Long id) {
        return orderRepo.findWithDetailsById(id)
                .map(OrderDetailResponse::from)                       // ✓ map khi Session còn mở
                .orElseThrow(() -> new OrderNotFoundException(id));
    }
}

public record OrderDetailResponse(Long id, String code, String customerName,
                                  BigDecimal totalAmount, List<Line> items) {

    public record Line(String productName, int quantity, BigDecimal unitPrice) {}

    static OrderDetailResponse from(Order o) {
        return new OrderDetailResponse(
            o.getId(),
            o.getCode(),
            o.getCustomer().getFullName(),
            o.getTotalAmount(),
            o.getItems().stream()
                .map(i -> new Line(i.getProduct().getName(), i.getQuantity(), i.getUnitPrice()))
                .toList());
    }
}
```

```yaml
spring:
  jpa:
    open-in-view: false        # ghi rõ, vừa tắt OSIV vừa tắt luôn dòng WARN lúc khởi động
```

Bỏ được luôn `@JsonIgnore` và `@JsonIgnoreProperties` trên entity: DTO không có proxy, cũng không có quan hệ hai chiều, nên Jackson không còn gì để vấp.

### Kiểm chứng bằng log và test, đừng đoán

Bật `logging.level.org.hibernate.SQL: DEBUG`. API giờ chỉ chạy **1 query**, và chạy trong service:

```sql
select o1_0.id, o1_0.code, ..., c1_0.full_name, ..., i1_0.quantity, ..., p1_0.name, ...
  from orders o1_0
  left join customers c1_0 on c1_0.id=o1_0.customer_id
  left join order_items i1_0 on o1_0.id=i1_0.order_id
  left join products p1_0 on p1_0.id=i1_0.product_id
  where o1_0.id=?
```

So với trước đó là 3 + N query (đơn 10 sản phẩm là 13 query), thời gian phản hồi giảm từ khoảng 60ms xuống khoảng 15ms. Nhưng con số không phải điểm chính: quan trọng là API không còn phụ thuộc vào việc Session có mở hay không.

Integration test đi qua đủ HTTP và Jackson, **không** đặt `@Transactional` trên class:

```java
@SpringBootTest
@AutoConfigureMockMvc
class OrderControllerTest {

    @Autowired MockMvc mockMvc;

    @Test
    void chiTietDon_traVeDayDu_khiTatOpenSessionInView() throws Exception {
        // seed: đơn ORDER_ID có 2 sản phẩm
        mockMvc.perform(get("/api/orders/{id}", ORDER_ID))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.customerName").value("Nguyễn Văn A"))
            .andExpect(jsonPath("$.items.length()").value(2))
            .andExpect(jsonPath("$.items[0].productName").isNotEmpty());
    }
}
```

> Test này chỉ có ý nghĩa khi `open-in-view: false` nằm trong config chung, không chỉ ở profile production. Nếu test chạy với OSIV bật thì nó pass ngay cả với code cũ.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"`LazyInitializationException` là gì? Bạn xử lý nó thế nào?"*

> "Quan hệ `LAZY` của Hibernate là một proxy hoặc collection chưa khởi tạo, nó cần Session còn mở để chạy query khi được truy cập lần đầu. Với Spring, Session mặc định sống bằng transaction, nên nếu entity ra khỏi service rồi mới chạm vào quan hệ lazy, ví dụ lúc Jackson serialize trong controller, thì sẽ gặp exception này.
>
> Spring Boot mặc định bật Open Session in View, giữ Session suốt request, nên lỗi bị che đi. Đổi lại, query chạy ngầm ở tầng view, dễ N+1 và giữ connection lâu. Những cách như chuyển sang `EAGER`, bật `enable_lazy_load_no_trans` hay đặt `@Transactional` ở controller thì em tránh, vì chúng chỉ che lỗi.
>
> Cách em làm là service không bao giờ trả entity ra ngoài: trong transaction, em fetch đủ những gì màn hình cần bằng `@EntityGraph` hoặc `JOIN FETCH` rồi map sang DTO. Màn hình chỉ đọc thì em query thẳng ra DTO.
>
> Ở dự án trước, bọn em tắt OSIV để xử lý N+1, thì API chi tiết đơn hàng văng `LazyInitializationException` vì đang trả entity ra JSON. Em chuyển API đó sang trả DTO, dùng một `@EntityGraph` cho đơn, khách và sản phẩm, nên từ 3 + N query còn 1 query. Em viết thêm integration test qua MockMvc với OSIV tắt để lỗi không quay lại."

---

## 6. Câu hỏi đào sâu

**"Open Session in View có hoàn toàn xấu không? Khi nào có thể bật?"**

> Không hẳn. Nó sinh ra cho ứng dụng render HTML phía server (JSP, Thymeleaf), nơi template cần chạm vào quan hệ lazy. Với app nhỏ, ít tải, OSIV giúp code đơn giản hơn.
>
> Với REST API thì em tắt, vì 3 lý do. Query chạy ngoài transaction ở tầng serialize, khó thấy và dễ N+1. Connection có thể bị giữ đến cuối request. Và tầng API bị gắn chặt vào cấu trúc entity. Dự án đang bật sẵn mà muốn tắt thì cần làm từ từ: bật log SQL, tìm những API có query chạy sau khi service trả về, sửa từng cái sang DTO, rồi mới tắt.

**"Ngoài lỗi lazy, trả entity thẳng ra API còn vấn đề gì?"**

> Có mấy vấn đề hay gặp. Quan hệ hai chiều (`Order` ↔ `OrderItem`) làm Jackson lặp vô hạn, phải vá bằng `@JsonIgnore` hoặc `@JsonManagedReference`. Proxy của Hibernate có thêm property `hibernateLazyInitializer`, làm Jackson lỗi `No serializer found for class org.hibernate.proxy.pojo.bytebuddy.ByteBuddyInterceptor`. Đó chính là lý do entity trong bài phải có `@JsonIgnoreProperties({"hibernateLazyInitializer", "handler"})`. Thêm một cột nhạy cảm vào entity (như `passwordHash`) là nó lộ ra API ngay. Đổi tên cột trong DB là làm vỡ hợp đồng API với frontend.
>
> Chiều ngược lại, nhận entity bằng `@RequestBody` thì client có thể gửi lên những field không được phép sửa (mass assignment). Nên cả request lẫn response em đều dùng `record` DTO.

**"Truyền entity vào method `@Async` thì sao?"**

> Method `@Async` chạy ở thread khác, không có Session của transaction gọi nó. Entity truyền sang là entity **detached**, chạm vào quan hệ lazy là lỗi. Kể cả khi không lỗi thì dữ liệu cũng có thể đã cũ.
>
> Em truyền ID, rồi bên trong method async gọi một method `@Transactional(readOnly = true)` ở bean khác để load lại đúng dữ liệu cần. Nếu việc async phải chờ transaction gốc commit xong (ví dụ gửi email xác nhận đơn), em dùng `@TransactionalEventListener(phase = AFTER_COMMIT)`. Như vậy bên async không đọc phải dữ liệu chưa commit, và cũng không gửi email cho một đơn đã bị rollback.

---

## 7. Ghi nhớ nhanh

- Quan hệ `LAZY` cần **Session còn mở**. Session mặc định sống bằng **transaction**, còn Jackson serialize **sau khi** transaction đã đóng.
- **Open Session in View** (mặc định bật) giữ Session suốt request: che mất lỗi, đẩy N+1 xuống tầng view, có thể giữ connection đến cuối request. Với REST API thì nên tắt.
- Cách sửa sai: `EAGER`, `enable_lazy_load_no_trans`, `@Transactional` ở controller, "chạm" vào collection cho nó load.
- Cách đúng: **service trả DTO**, trong transaction thì fetch đủ bằng `@EntityGraph`/`JOIN FETCH`. Màn hình chỉ đọc thì query thẳng ra DTO.
- Gửi sang thread khác hoặc lưu cache thì truyền **ID** hoặc DTO, không truyền entity. Test **không** đặt `@Transactional` để lỗi lộ ra.
