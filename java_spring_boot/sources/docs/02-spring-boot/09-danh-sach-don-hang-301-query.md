---
title: "Trang danh sách đơn hàng chạy 301 câu query"
number: 9
read_time: 11
frequency: 5
level: Mid
description: "Hibernate N+1: vì sao `EAGER` cũng không cứu được, `JOIN FETCH` + phân trang bị phân trang trên RAM, và khi nào dùng `@EntityGraph`, batch fetching, query 2 bước hay DTO projection."
tags:
  - spring
  - jpa
  - hibernate
  - performance
---

# Bài 09: Trang danh sách đơn hàng chạy 301 câu query

> **Phần 2: Spring Boot** · Thời gian đọc: ~11 phút · Stack: Java 21, Spring Boot 3.x, Spring Data JPA (Hibernate 6), PostgreSQL
>
> **Sau bài này bạn trả lời được:** N+1 query là gì, phát hiện bằng cách nào? Vì sao `JOIN FETCH` kèm phân trang lại nguy hiểm? Khi nào dùng `@EntityGraph`, `@BatchSize`, khi nào dùng DTO projection?

---

## 1. Bối cảnh

Ticket từ team CSKH:

> "Trang **Quản lý đơn hàng** load mất gần 3 giây. Giờ cao điểm thì thỉnh thoảng bị timeout."

Trang này hiển thị 100 đơn mỗi trang. Mỗi đơn có mã đơn, tên khách, tỉnh/thành giao hàng, số sản phẩm và tổng tiền. Ở local thì trang chạy rất nhanh, chỉ khoảng 30ms.

Mở APM (hoặc bật log SQL) cho một request ở staging thì thấy:

```sql
select ... from orders o1_0 where o1_0.status=? order by o1_0.created_at desc fetch first ? rows only
select ... from customers c1_0 where c1_0.id=?          -- lặp lại 100 lần
select ... from addresses a1_0 where a1_0.id=?          -- lặp lại 100 lần
select ... from order_items i1_0 where i1_0.order_id=?  -- lặp lại 100 lần
```

Tổng cộng 1 + 100 + 100 + 100 = **301 query** cho một lần mở trang. Mỗi query chỉ mất vài ms, nhưng nhân với 301 lần đi về giữa app và DB, cộng thêm lúc DB đang tải cao, thì thành gần 3 giây.

Code lúc đó:

```java
@Entity
@Table(name = "orders")
@Getter
public class Order {

    @Id
    @GeneratedValue(strategy = GenerationType.SEQUENCE)
    private Long id;

    private String code;

    @Enumerated(EnumType.STRING)
    private OrderStatus status;

    private BigDecimal totalAmount;
    private Instant createdAt;

    @ManyToOne                                   // không ghi fetch → mặc định EAGER
    @JoinColumn(name = "customer_id")
    private Customer customer;

    @ManyToOne(fetch = FetchType.LAZY)
    @JoinColumn(name = "delivery_address_id")
    private Address deliveryAddress;

    @OneToMany(mappedBy = "order")               // @OneToMany mặc định LAZY
    private List<OrderItem> items = new ArrayList<>();
}
```

```java
public interface OrderRepository extends JpaRepository<Order, Long> {
    Page<Order> findByStatus(OrderStatus status, Pageable pageable);
}

@Service
@RequiredArgsConstructor
public class AdminOrderService {

    private final OrderRepository orderRepo;

    @Transactional(readOnly = true)
    public Page<OrderRow> listOrders(OrderStatus status, Pageable pageable) {
        return orderRepo.findByStatus(status, pageable).map(OrderRow::from);
    }
}

public record OrderRow(Long id, String code, String customerName, String city,
                       int itemCount, BigDecimal totalAmount) {

    static OrderRow from(Order o) {
        return new OrderRow(
            o.getId(),
            o.getCode(),
            o.getCustomer().getFullName(),
            o.getDeliveryAddress().getCity(),
            o.getItems().size(),
            o.getTotalAmount());
    }
}
```

Nhìn qua thì không thấy gì sai: một method repository, một lần `map` sang DTO. Không có vòng lặp nào gọi DB cả.

---

## 2. Vì sao xảy ra: fetch type quyết định *khi nào* load, không quyết định load *bằng mấy query*

Với Hibernate, mỗi quan hệ trong entity có hai câu hỏi riêng:

1. **Khi nào** load? `EAGER` là load ngay, `LAZY` là đợi đến lúc code chạm vào.
2. **Load bằng cách nào?** JOIN chung với query chính, hay mỗi bản ghi một query riêng.

`fetch = EAGER/LAZY` chỉ trả lời câu 1. Nếu bạn không nói gì cho câu 2 thì Hibernate chọn cách đơn giản nhất: **mỗi bản ghi một query**.

Đi qua từng quan hệ trong ví dụ:

```
findByStatus(...)  ──► select ... from orders ... fetch first 100 rows      (1 query)
     │
     │  customer là EAGER nhưng query chính (JPQL sinh từ tên method) không JOIN nó
     │  → Hibernate load bù NGAY sau query chính, mỗi khách một câu
     ├──► select ... from customers where id=?                              (×100)
     │
.map(OrderRow::from)   ── lặp qua 100 đơn
     ├── o.getDeliveryAddress().getCity()  → proxy LAZY bị chạm
     │       └──► select ... from addresses where id=?                      (×100)
     └── o.getItems().size()               → collection LAZY bị chạm
             └──► select ... from order_items where order_id=?              (×100)
```

Đây chính là **N+1**: 1 query lấy N bản ghi, sau đó N query nữa cho mỗi quan hệ.

Lưu ý: `EAGER` **không** chữa được N+1. Nó chỉ đẩy N query lên chạy sớm hơn, và tệ hơn nữa là chạy ở **mọi chỗ** dùng `Order`, kể cả chỗ không cần tên khách.

### Vì sao local lại nhanh?

Hibernate có **cache cấp 1** (persistence context): trong cùng một transaction, entity nào đã load theo ID rồi thì không query lại nữa.

- Ở local: 20 đơn thuộc 3 khách test, nên chỉ có 3 query `customers` cộng 3 query `addresses`, và mỗi query dưới 1ms vì DB nằm ngay trên máy.
- Ở staging: 100 đơn thuộc khoảng 100 khách khác nhau, nên đủ 100 query cho mỗi quan hệ, và mỗi query đi qua mạng.

> Nếu `spring.jpa.open-in-view` để mặc định (`true`) mà bạn trả entity thẳng ra controller, thì N+1 còn xảy ra lúc Jackson serialize JSON, nằm ngoài service nên càng khó thấy. Bài 10 nói kỹ về chuyện này.

Quy tắc rút ra: **mọi quan hệ để `LAZY`, và mỗi màn hình tự khai báo nó cần fetch những gì.**

---

## 3. Các cách sửa

### Bước 0: Đưa mọi quan hệ về `LAZY`

```java
@ManyToOne(fetch = FetchType.LAZY)              // ✓ ghi rõ, vì @ManyToOne/@OneToOne mặc định EAGER
@JoinColumn(name = "customer_id")
private Customer customer;
```

Bước này chưa giảm được query nào: nó chỉ chuyển 100 query `customers` từ lúc gọi repository sang lúc mapping. Nhưng nhờ đó quyền quyết định thuộc về từng query, chứ không bị gắn cứng vào entity.

### Cách A: `JOIN FETCH` / `@EntityGraph` cho quan hệ to-one

Với `@ManyToOne` và `@OneToOne`, JOIN không làm tăng số dòng trả về: mỗi đơn vẫn là đúng 1 dòng. Vì vậy fetch luôn trong query chính là an toàn, kể cả khi có phân trang.

```java
// Trước
Page<Order> findByStatus(OrderStatus status, Pageable pageable);

// Sau: giữ nguyên method, chỉ khai báo cần fetch gì
@EntityGraph(attributePaths = {"customer", "deliveryAddress"})
Page<Order> findByStatus(OrderStatus status, Pageable pageable);
```

Viết bằng JPQL thì tương đương:

```java
@Query(value = """
        select o from Order o
        join fetch o.customer
        join fetch o.deliveryAddress
        where o.status = :status
        """,
       countQuery = "select count(o) from Order o where o.status = :status")
Page<Order> findByStatus(OrderStatus status, Pageable pageable);
```

> Có `Pageable` thì nên khai báo `countQuery`. Spring Data tự sinh câu count từ JPQL được, nhưng câu tự sinh vẫn còn JOIN thừa, và gặp `join fetch` thì có thể lỗi.

`@EntityGraph` hợp với các method sinh từ tên và những trường hợp chỉ cần thêm fetch. `JOIN FETCH` hợp khi query đã phải viết tay.

### Bẫy: `JOIN FETCH` collection kèm phân trang

Cách tự nhiên tiếp theo là fetch luôn `items`:

```java
@EntityGraph(attributePaths = {"customer", "deliveryAddress", "items"})   // ✗
Page<Order> findByStatus(OrderStatus status, Pageable pageable);
```

Chạy thì vẫn ra kết quả đúng, nhưng log có dòng:

```
HHH90003004: firstResult/maxResults specified with collection fetch; applying in memory
```

JOIN với collection làm mỗi đơn thành nhiều dòng (một đơn 5 sản phẩm là 5 dòng). Lúc này `LIMIT 100` trong SQL sẽ cắt sai, nên Hibernate **bỏ hẳn LIMIT**: nó kéo **toàn bộ** đơn có `status = PAID` về RAM, rồi mới cắt lấy 100 đơn. Bảng nhỏ thì không thấy gì, nhưng bảng vài trăm nghìn đơn là heap tăng vọt.

Nên bật cờ sau để lỗi này nổ ngay từ lúc dev, thay vì chỉ là một dòng warning:

```yaml
spring:
  jpa:
    properties:
      hibernate:
        query:
          fail_on_pagination_over_collection_fetch: true
```

Với collection thì dùng cách B hoặc C.

### Cách B: Batch fetching cho collection (đơn giản nhất)

Vẫn để `items` là LAZY, nhưng khi phải load thì Hibernate load **một lần cho nhiều đơn**:

```java
@OneToMany(mappedBy = "order")
@BatchSize(size = 100)                          // org.hibernate.annotations.BatchSize
private List<OrderItem> items = new ArrayList<>();
```

Hoặc bật cho toàn bộ ứng dụng (khuyên dùng):

```yaml
spring:
  jpa:
    properties:
      hibernate:
        default_batch_fetch_size: 100
```

Lúc mapping chạm vào `items` của đơn đầu tiên, Hibernate nhìn trong persistence context thấy còn 99 đơn nữa chưa load `items`, nên gom lại thành 1 query:

```sql
select ... from order_items i1_0 where i1_0.order_id in (?, ?, ?, ..., ?)   -- 1 query thay cho 100
```

> Tùy phiên bản Hibernate 6 và dialect, câu `in (...)` này có thể hiện dưới dạng `= any (?)` với một tham số mảng. Cơ chế vẫn y như vậy.

Cách này không đổi query nào, không đổi code mapping, và cũng chữa luôn N+1 ở những màn hình bạn chưa kịp để ý. Vì vậy nhiều team bật `default_batch_fetch_size` (khoảng 50–100) như một cấu hình mặc định.

### Cách C: Query 2 bước (khi cần kiểm soát chặt)

Bước 1 phân trang trên ID, bước 2 fetch chi tiết cho đúng những ID đó:

```java
@Query("select o.id from Order o where o.status = :status")
Page<Long> findIdsByStatus(OrderStatus status, Pageable pageable);

@Query("""
        select o from Order o
        join fetch o.customer
        join fetch o.deliveryAddress
        left join fetch o.items
        where o.id in :ids
        """)
List<Order> findWithDetailsByIdIn(List<Long> ids);
```

```java
@Transactional(readOnly = true)
public Page<OrderRow> listOrders(OrderStatus status, Pageable pageable) {
    Page<Long> ids = orderRepo.findIdsByStatus(status, pageable);

    Map<Long, Order> byId = orderRepo.findWithDetailsByIdIn(ids.getContent()).stream()
            .collect(Collectors.toMap(Order::getId, Function.identity()));

    // Câu "where id in" không giữ thứ tự, nên sắp lại theo thứ tự của trang
    return ids.map(id -> OrderRow.from(byId.get(id)));
}
```

Tổng là 3 query (ID, count, chi tiết), và LIMIT chạy đúng ở DB.

> Từ Hibernate 6 không cần viết `select distinct o` khi `join fetch` collection nữa: Hibernate tự loại các `Order` trùng trong kết quả. Hibernate 5 thì vẫn phải có `distinct`.

### Cách D: DTO projection (màn hình chỉ đọc)

Trang danh sách chỉ cần 6 cột, không sửa gì cả. Vậy thì không cần load entity, cứ để DB trả thẳng về DTO:

```java
@Query(value = """
        select new com.shop.order.OrderRow(
            o.id, o.code, c.fullName, a.city, size(o.items), o.totalAmount)
        from Order o
        join o.customer c
        join o.deliveryAddress a
        where o.status = :status
        """,
       countQuery = "select count(o) from Order o where o.status = :status")
Page<OrderRow> findRows(OrderStatus status, Pageable pageable);
```

`size(o.items)` được dịch thành một subquery `count(*)`, nên chỉ có 2 query cho cả trang. Hibernate không phải tạo entity, không giữ snapshot để dirty checking, nên đây là cách **nhanh và nhẹ nhất**. Đổi lại, bạn không có entity để sửa, và nếu màn hình cần thêm cột thì phải sửa query.

### Chọn cách nào

| Tình huống | Cách dùng |
|---|---|
| Quan hệ to-one (`@ManyToOne`, `@OneToOne`), có hay không phân trang | `@EntityGraph` / `JOIN FETCH` (cách A) |
| Collection, có phân trang | `default_batch_fetch_size` (cách B), cần chặt hơn thì query 2 bước (cách C) |
| Collection, không phân trang (chi tiết 1 đơn) | `JOIN FETCH` collection thoải mái |
| Màn hình danh sách/báo cáo chỉ đọc | DTO projection (cách D) |
| Cần sửa entity sau khi load | Load entity (A + B), **không** dùng projection |

---

## 4. Code sau khi sửa

Trong dự án mình chọn A + B: entity vẫn dùng lại được cho màn hình khác, sửa ít code, và batch size toàn cục chặn luôn các N+1 chưa phát hiện.

```java
@Entity
@Table(name = "orders")
@Getter
public class Order {

    @Id
    @GeneratedValue(strategy = GenerationType.SEQUENCE)
    private Long id;

    private String code;

    @Enumerated(EnumType.STRING)
    private OrderStatus status;

    private BigDecimal totalAmount;
    private Instant createdAt;

    @ManyToOne(fetch = FetchType.LAZY)          // ✓ mọi quan hệ đều LAZY
    @JoinColumn(name = "customer_id")
    private Customer customer;

    @ManyToOne(fetch = FetchType.LAZY)
    @JoinColumn(name = "delivery_address_id")
    private Address deliveryAddress;

    @OneToMany(mappedBy = "order")
    private List<OrderItem> items = new ArrayList<>();
}

public interface OrderRepository extends JpaRepository<Order, Long> {

    @EntityGraph(attributePaths = {"customer", "deliveryAddress"})   // ✓ to-one: JOIN luôn
    Page<Order> findByStatus(OrderStatus status, Pageable pageable);
}

@Service
@RequiredArgsConstructor
public class AdminOrderService {

    private final OrderRepository orderRepo;

    @Transactional(readOnly = true)
    public Page<OrderRow> listOrders(OrderStatus status, Pageable pageable) {
        return orderRepo.findByStatus(status, pageable).map(OrderRow::from);   // items: 1 query batch
    }
}
```

```yaml
spring:
  jpa:
    open-in-view: false
    properties:
      hibernate:
        default_batch_fetch_size: 100
        query:
          fail_on_pagination_over_collection_fetch: true
```

### Kiểm chứng bằng log và test, đừng đoán

Ở profile dev, bật log SQL và thống kê của Hibernate:

```yaml
logging:
  level:
    org.hibernate.SQL: DEBUG
spring:
  jpa:
    properties:
      hibernate:
        generate_statistics: true      # chỉ bật ở dev/test, không bật ở production
```

Mỗi session kết thúc, Hibernate in ra một khối `Session Metrics`. **Trước** khi sửa:

```
Session Metrics {
    ...
    2614500000 nanoseconds spent executing 301 JDBC statements;
    ...
}
```

**Sau** khi sửa (log SQL đã rút gọn):

```sql
select o1_0.id, ..., c1_0.full_name, ..., d1_0.city, ...
  from orders o1_0
  left join customers c1_0 on c1_0.id=o1_0.customer_id
  left join addresses d1_0 on d1_0.id=o1_0.delivery_address_id
  where o1_0.status=? order by o1_0.created_at desc fetch first ? rows only
select count(o1_0.id) from orders o1_0 where o1_0.status=?
select ... from order_items i1_0 where i1_0.order_id in (?, ?, ..., ?)
```

```
Session Metrics {
    ...
    41200000 nanoseconds spent executing 3 JDBC statements;
    ...
}
```

Từ 301 xuống còn **3 query**. Thời gian phản hồi trên staging giảm từ khoảng 2,8 giây xuống khoảng 90ms.

Viết thêm một test đếm số query để N+1 không quay lại khi có người thêm cột mới vào trang:

```java
@SpringBootTest
@ActiveProfiles("test")                         // profile test có generate_statistics: true
class AdminOrderServiceTest {

    @Autowired AdminOrderService service;
    @Autowired EntityManagerFactory emf;

    @Test
    void trangDanhSachDon_khongBiNPlus1() {
        // seed: 100 đơn của 100 khách KHÁC NHAU, mỗi đơn 2–3 sản phẩm
        Statistics stats = emf.unwrap(SessionFactory.class).getStatistics();
        stats.clear();

        var page = service.listOrders(OrderStatus.PAID,
                PageRequest.of(0, 100, Sort.by(Sort.Direction.DESC, "createdAt")));

        assertThat(page.getContent()).hasSize(100);
        assertThat(stats.getPrepareStatementCount()).isLessThanOrEqualTo(3);
    }
}
```

> Dữ liệu test phải có **nhiều khách khác nhau**. Nếu 100 đơn đều thuộc 1 khách thì cache cấp 1 che mất N+1, test vẫn pass mà production vẫn chậm. Đây cũng chính là lý do trang này chạy nhanh ở local.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"N+1 query là gì? Bạn phát hiện và xử lý nó thế nào?"*

> "N+1 là khi mình lấy N bản ghi bằng 1 query, rồi mỗi bản ghi lại sinh thêm 1 query để load quan hệ. Nguyên nhân là Hibernate mặc định load từng quan hệ bằng query riêng theo ID. `LAZY` hay `EAGER` chỉ đổi thời điểm load, không đổi số query, nên để `EAGER` cũng không chữa được.
>
> Để phát hiện, em bật log `org.hibernate.SQL` và `generate_statistics` ở môi trường dev, hoặc xem số SQL span của một request trên APM. Em cũng viết test đếm số query cho những API quan trọng.
>
> Cách xử lý tùy trường hợp. Quan hệ to-one thì em dùng `@EntityGraph` hoặc `JOIN FETCH`, có phân trang vẫn an toàn. Collection mà có phân trang thì không `JOIN FETCH` được, vì Hibernate sẽ phân trang trên RAM. Lúc đó em dùng `default_batch_fetch_size`, hoặc query 2 bước: lấy ID trước rồi fetch chi tiết. Còn màn hình chỉ đọc thì em projection thẳng ra DTO.
>
> Ở dự án trước, trang quản lý đơn hàng của admin chạy 301 query cho 100 đơn, mất gần 3 giây. Em chuyển hết quan hệ về `LAZY`, dùng `@EntityGraph` cho khách hàng và địa chỉ, bật batch size 100 cho danh sách sản phẩm, thì còn 3 query, khoảng 90ms. Sau đó em thêm test đếm query để lỗi không quay lại."

---

## 6. Câu hỏi đào sâu

**"Sao không để mọi quan hệ là `EAGER` cho xong?"**

> Có 2 lý do. Thứ nhất, `EAGER` không chữa được N+1: khi query bằng JPQL hoặc method sinh từ tên, Hibernate vẫn load quan hệ `EAGER` bằng từng query riêng ngay sau query chính. Thứ hai, `EAGER` gắn cứng vào entity, nên mọi chỗ dùng `Order` đều phải trả giá, kể cả API chỉ cần mã đơn. Mà đã là `EAGER` thì gần như không "tắt" được cho riêng một query: JPA có fetch graph (`jakarta.persistence.fetchgraph`) về lý thuyết làm được việc này, nhưng Hibernate không áp dụng nó đầy đủ để biến `EAGER` thành `LAZY`. Ngược lại, `LAZY` thì luôn "bật" được bằng `JOIN FETCH` hoặc `@EntityGraph`.

**"Cần fetch 2 collection cùng lúc, ví dụ `items` và `payments`, thì sao?"**

> `JOIN FETCH` 2 collection kiểu `List` sẽ gặp `MultipleBagFetchException: cannot simultaneously fetch multiple bags`. Đổi sang `Set` thì hết exception, nhưng query sinh ra **tích Descartes**: đơn có 10 sản phẩm và 5 lần thanh toán thành 50 dòng, dữ liệu lớn là rất chậm.
>
> Cách đúng là tách thành 2 query trong cùng transaction: query 1 `join fetch o.items`, query 2 `join fetch o.payments` với cùng danh sách ID. Nhờ persistence context, cả 2 lần đều trả về cùng một object `Order`, nên sau 2 query thì cả 2 collection đều đã được load. Hoặc đơn giản hơn là để batch fetching lo.

**"`JOIN` khác `JOIN FETCH` thế nào? Viết `join fetch o.items i where i.status = 'ACTIVE'` có vấn đề gì không?"**

> `JOIN` thường chỉ để lọc hoặc lấy cột, không nạp dữ liệu vào quan hệ của entity, nên gọi `getItems()` vẫn sinh query. `JOIN FETCH` thì nạp luôn dữ liệu vào collection.
>
> Lọc trên alias của `JOIN FETCH` là bẫy: collection `items` lúc này **chỉ chứa** các item `ACTIVE`, nhưng Hibernate coi đó là collection đầy đủ. Code sau đó mà sửa và lưu lại thì có thể làm sai dữ liệu. Muốn lọc thì dùng một `JOIN` riêng để lọc, hoặc query thẳng `OrderItem` / projection ra DTO.

**"`default_batch_fetch_size` nên đặt bao nhiêu? Đặt 1000 cho chắc được không?"**

> Thường đặt trong khoảng 50–100, bằng hoặc lớn hơn page size hay dùng một chút. Đặt quá lớn thì mỗi query batch phải chuyển nhiều ID hơn, trong khi phần lớn màn hình không cần nhiều đến vậy. Trên DB không hỗ trợ tham số mảng, Hibernate sinh câu `IN (?, ?, ...)`. Lúc đó mỗi độ dài danh sách khác nhau là một câu SQL khác nhau, làm tốn cache của statement và query plan, và có DB còn giới hạn số phần tử trong `IN` (Oracle tối đa 1000). Với PostgreSQL, Hibernate 6 dùng `= any(?)` với một tham số mảng nên chỉ có một câu SQL, không bị vấn đề này. Với 100 đơn mỗi trang, batch 100 là đủ để mỗi quan hệ chỉ còn 1 query.

---

## 7. Ghi nhớ nhanh

- **N+1** = 1 query lấy danh sách + N query load quan hệ. `EAGER` **không** chữa được, nó chỉ chạy N query sớm hơn.
- Mọi quan hệ để `LAZY` (nhớ là `@ManyToOne`/`@OneToOne` mặc định `EAGER`), **mỗi query tự khai báo cần fetch gì**.
- To-one: `@EntityGraph`/`JOIN FETCH`. Collection + phân trang: **không** `JOIN FETCH` (`HHH90003004`, phân trang trên RAM), dùng `default_batch_fetch_size` hoặc query 2 bước.
- Màn hình chỉ đọc: **DTO projection**, nhanh và nhẹ nhất.
- Phát hiện: log `org.hibernate.SQL`, `generate_statistics`, APM. Chặn tái phát bằng **test đếm query**, dữ liệu test phải có nhiều khách khác nhau.
