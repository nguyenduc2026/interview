---
title: "Mở trang 10.000 của danh sách thì mất 2 giây"
number: 20
read_time: 11
frequency: 4
level: Mid
description: "Vì sao `OFFSET` càng sâu càng chậm, câu `count(*)` ẩn trong `Page` của Spring Data, dữ liệu bị lặp hoặc mất khi cuộn vô hạn, và cách chuyển sang keyset (cursor) pagination: index, tie-breaker, mã hóa cursor."
tags:
  - postgresql
  - pagination
  - performance
  - api
---

# Bài 20: Mở trang 10.000 của danh sách thì mất 2 giây

> **Phần 3: Database** · Thời gian đọc: ~11 phút · Stack: Java 21, Spring Boot 3.x, Spring Data JPA, PostgreSQL
>
> **Sau bài này bạn trả lời được:** Vì sao `OFFSET` lớn lại chậm? Keyset (cursor) pagination là gì, khác offset thế nào? `Page` và `Slice` trong Spring Data khác nhau ra sao?

---

## 1. Bối cảnh

API danh sách đơn hàng cho đối tác dùng phân trang kiểu quen thuộc:

```
GET /api/partner/orders?page=0&size=20
```

Bảng `orders` có khoảng 5 triệu dòng, đã có index trên `created_at`. Ba vấn đề lần lượt xuất hiện:

1. **Đối tác đồng bộ dữ liệu bằng cách quét từ `page=0` đến hết.** Những trang đầu mất khoảng 20ms. Đến `page=10000` thì mất khoảng 2 giây, và trang cuối thì timeout.
2. Ngay cả trang đầu tiên, APM cũng cho thấy mỗi request chạy **2 query**, và query thứ hai chiếm khoảng 400ms.
3. App mobile dùng chính API này để cuộn vô hạn. Khách phàn nàn **có đơn bị lặp 2 lần**, và có đơn mới thì **bị mất**.

Code:

```java
public interface OrderRepository extends JpaRepository<Order, Long> {
    Page<Order> findAllByOrderByCreatedAtDesc(Pageable pageable);
}

@GetMapping("/api/partner/orders")
public Page<OrderDto> list(@RequestParam int page, @RequestParam int size) {
    return orderRepo.findAllByOrderByCreatedAtDesc(PageRequest.of(page, size)).map(OrderDto::from);
}
```

---

## 2. Vì sao xảy ra

### `OFFSET` phải đọc rồi bỏ đi mọi dòng phía trước

`page=10000&size=20` thành:

```sql
select ... from orders order by created_at desc offset 200000 rows fetch first 20 rows only
```

DB không thể "nhảy" thẳng tới dòng thứ 200.000. Index chỉ biết thứ tự, không biết vị trí. Nó phải đi qua 200.020 dòng, bỏ 200.000 dòng đầu và trả về 20 dòng cuối:

```
Limit  (actual time=1843.2..1843.4 rows=20 loops=1)
  ->  Index Scan Backward using idx_orders_created_at on orders
        (actual time=0.03..1835.7 rows=200020 loops=1)
Execution Time: 1843.6 ms
```

`rows=200020` nói lên tất cả: chi phí tăng **tuyến tính theo số trang**. Trang 1 đọc 20 dòng, trang 10.000 đọc 200.020 dòng. Đối tác quét hết thì tổng số dòng phải đọc tăng theo bình phương.

### `Page` chạy thêm một câu `count(*)`

Để trả về `totalElements` và `totalPages`, Spring Data chạy thêm:

```sql
select count(o1_0.id) from orders o1_0
```

`count(*)` trên PostgreSQL phải đếm thật, không có con số lưu sẵn: 5 triệu dòng là khoảng 400ms, **ở mọi trang**, kể cả trang đầu.

### Dữ liệu thay đổi trong lúc cuộn làm lệch offset

```
Lúc tải trang 1 (offset 0):    [D100 D99 ... D81]
—— 3 đơn mới D101, D102, D103 được tạo ——
Lúc tải trang 2 (offset 20):   [D83 D82 D81 D80 ... ]   ← D83, D82, D81 hiện lại lần 2
```

Offset tính theo **vị trí**, mà vị trí của mọi dòng bị đẩy xuống khi có dòng mới chèn lên đầu. Ngược lại, khi có dòng bị xóa thì một vài dòng bị đẩy lên, rơi vào trang đã xem, và người dùng không bao giờ thấy chúng.

Quy tắc rút ra: **đừng phân trang theo vị trí ("bỏ qua N dòng"), hãy phân trang theo giá trị ("lấy những dòng sau dòng cuối cùng tôi đã thấy").**

---

## 3. Các cách làm

### Cách A: Keyset (cursor) pagination

Thay vì "bỏ qua 200.000 dòng", client gửi lên **giá trị của dòng cuối cùng** ở trang trước. Câu query lấy tiếp từ đó:

```sql
-- Trang đầu
select ... from orders
order by created_at desc, id desc
limit 20;

-- Trang sau: (created_at, id) của dòng cuối trang trước là ('2026-12-01 10:15:00', 98231)
select ... from orders
where (created_at, id) < ('2026-12-01 10:15:00', 98231)
order by created_at desc, id desc
limit 20;
```

Kèm theo một index khớp với thứ tự sort:

```sql
CREATE INDEX CONCURRENTLY idx_orders_created_id ON orders (created_at, id);
```

DB dùng index để nhảy thẳng tới vị trí `(created_at, id)` (bài 17), rồi đọc 20 dòng. Trang 1 hay trang 10.000 đều tốn như nhau.

Ba chi tiết quyết định đúng hay sai:

1. **Phải có cột tie-breaker duy nhất** (`id`). Nếu chỉ sort theo `created_at` mà có 30 đơn cùng một mili-giây, thì điều kiện `created_at < x` sẽ bỏ sót những dòng trùng giá trị với dòng cuối.
2. **So sánh theo bộ** `(created_at, id) < (?, ?)`. Đây là row value comparison, PostgreSQL hỗ trợ và dùng được index cho nó. Viết tay thì tương đương `created_at < ? OR (created_at = ? AND id < ?)`.
3. **Thứ tự `ORDER BY` phải trùng hoàn toàn với điều kiện và với index.** Đổi chiều sort một cột là phải đổi cả điều kiện.

Đánh đổi:

- Không nhảy tới "trang 50" được, chỉ đi tiếp hoặc đi lùi.
- Không có tổng số trang.
- Mỗi kiểu sort mà người dùng được chọn cần index và cursor riêng.

### Cách B: `Slice` thay cho `Page`, bỏ câu `count(*)`

Nếu giao diện chỉ cần nút "Xem thêm" chứ không cần "Trang 3/250000":

```java
Slice<Order> findAllByOrderByCreatedAtDesc(Pageable pageable);
```

`Slice` lấy `size + 1` dòng để biết còn trang sau hay không, và **không** chạy `count`. Cách này sửa được vấn đề số 2, nhưng vẫn dùng offset, nên không sửa được vấn đề 1 và 3.

Nếu giao diện thật sự cần hiển thị tổng, có thể dùng số ước lượng của PostgreSQL (`select reltuples from pg_class where relname = 'orders'`), hiển thị kiểu "khoảng 5 triệu đơn". Hoặc chỉ đếm khi có bộ lọc làm tập kết quả nhỏ lại.

### Cách C: Giới hạn độ sâu (khi buộc phải giữ số trang)

Màn hình admin cần nút "trang 1, 2, 3...": cho phép offset, nhưng chặn ở một mức hợp lý, ví dụ tối đa 100 trang. Muốn xem sâu hơn thì phải lọc (theo ngày, trạng thái, khách). Thực tế không ai đọc trang 10.000 bằng mắt. Ai đi sâu như vậy thường là bot, hoặc là một hệ thống nên được cấp API đồng bộ riêng.

> Nếu bắt buộc offset sâu trên bảng có dòng rộng, có thể dùng **deferred join**: phân trang trên subquery chỉ lấy `id` (đọc được từ index), rồi mới join lấy dữ liệu đầy đủ cho 20 dòng. Vẫn phải đi qua N dòng, nhưng mỗi dòng rẻ hơn nhiều.
> ```sql
> select o.* from orders o
> join (select id from orders order by created_at desc, id desc offset 200000 limit 20) t using (id)
> order by o.created_at desc, o.id desc;
> ```

### So sánh

| Cách làm | Ưu điểm | Nhược điểm | Khi nào chọn |
|---|---|---|---|
| Offset (`Page`) | Đơn giản, nhảy trang tùy ý, có tổng số | Càng sâu càng chậm, `count(*)` mỗi request, lặp hoặc mất dòng khi dữ liệu đổi | Bảng nhỏ, admin có bộ lọc, giới hạn độ sâu |
| Offset + `Slice` | Bỏ được `count(*)` | Vẫn chậm khi sâu, vẫn lặp hoặc mất dòng | Nút "Xem thêm" trên tập dữ liệu nhỏ |
| **Keyset / cursor** | Nhanh như nhau ở mọi độ sâu, ổn định khi dữ liệu thay đổi | Không nhảy trang, mỗi kiểu sort cần index riêng, code phức tạp hơn | Cuộn vô hạn, API cho đối tác đồng bộ, export, bảng lớn |

---

## 4. Code sau khi sửa

API mới trả về `nextCursor` thay cho số trang:

```
GET /api/partner/orders?size=20
GET /api/partner/orders?size=20&cursor=eyJ0IjoiMjAyNi0xMi0wMVQxMDoxNTowMFoiLCJpZCI6OTgyMzF9
```

```java
public interface OrderRepository extends JpaRepository<Order, Long> {

    @Query(value = """
            select * from orders
            order by created_at desc, id desc
            limit :limit
            """, nativeQuery = true)
    List<Order> findFirstPage(int limit);

    @Query(value = """
            select * from orders
            where (created_at, id) < (:createdAt, :id)
            order by created_at desc, id desc
            limit :limit
            """, nativeQuery = true)
    List<Order> findPageAfter(Instant createdAt, long id, int limit);
}
```

```java
/** Cursor = vị trí của dòng cuối cùng đã trả về. Client coi nó là một chuỗi bí ẩn, chỉ việc gửi lại. */
public record OrderCursor(Instant createdAt, long id) {

    private static final Base64.Encoder ENC = Base64.getUrlEncoder().withoutPadding();
    private static final Base64.Decoder DEC = Base64.getUrlDecoder();

    public String encode() {
        return ENC.encodeToString((createdAt + "|" + id).getBytes(StandardCharsets.UTF_8));
    }

    public static OrderCursor decode(String raw) {
        try {
            String[] parts = new String(DEC.decode(raw), StandardCharsets.UTF_8).split("\\|");
            return new OrderCursor(Instant.parse(parts[0]), Long.parseLong(parts[1]));
        } catch (RuntimeException e) {
            throw new InvalidCursorException(raw);           // → 400 Bad Request
        }
    }
}

public record CursorPage<T>(List<T> items, String nextCursor) {}
```

```java
@Service
@RequiredArgsConstructor
public class PartnerOrderService {

    private static final int MAX_SIZE = 100;
    private final OrderRepository orderRepo;

    @Transactional(readOnly = true)
    public CursorPage<OrderDto> list(String cursor, int size) {
        int limit = Math.min(size, MAX_SIZE);

        List<Order> rows;
        if (cursor == null) {
            rows = orderRepo.findFirstPage(limit + 1);               // lấy thừa 1 dòng để biết còn trang sau không
        } else {
            OrderCursor after = OrderCursor.decode(cursor);
            rows = orderRepo.findPageAfter(after.createdAt(), after.id(), limit + 1);
        }

        boolean hasNext = rows.size() > limit;
        List<Order> page = hasNext ? rows.subList(0, limit) : rows;

        String next = hasNext
                ? new OrderCursor(page.getLast().getCreatedAt(), page.getLast().getId()).encode()
                : null;
        return new CursorPage<>(page.stream().map(OrderDto::from).toList(), next);
    }
}
```

- `getLast()` là method mới của `List` từ Java 21 (Sequenced Collections).
- Cursor được mã hóa Base64 để client không tự "chế" ra cursor, và để sau này đổi cấu trúc bên trong mà không làm vỡ API.
- Giá trị trong cursor lấy từ dòng đọc lên từ DB, nên khớp với độ chính xác micro giây của `timestamptz`.

> Spring Data từ 3.1 có sẵn keyset qua `ScrollPosition` và `Window<T>`, ví dụ `Window<Order> findFirst20ByOrderByCreatedAtDescIdDesc(ScrollPosition position)`. Dùng được, nhưng bạn vẫn phải tự tạo index khớp với thứ tự sort, và tự mã hóa vị trí thành cursor cho client. Viết SQL tay như trên thì dễ đọc `EXPLAIN` và dễ giải thích hơn.

### Kiểm chứng bằng `EXPLAIN`

```
Limit  (actual time=0.031..0.074 rows=21 loops=1)
  ->  Index Scan Backward using idx_orders_created_id on orders
        (actual time=0.030..0.071 rows=21 loops=1)
        Index Cond: (ROW(created_at, id) < ROW('2026-12-01 10:15:00+00'::timestamp with time zone, '98231'::bigint))
Execution Time: 0.095 ms
```

`rows=21` thay cho `rows=200020`. Quét từ đầu đến cuối 5 triệu đơn, mỗi trang đều tốn khoảng 0,1ms trong DB. Thời gian để đối tác đồng bộ hết dữ liệu giảm từ vài giờ (và hay timeout) xuống còn vài phút, chủ yếu là thời gian truyền dữ liệu.

Viết thêm một test chèn dữ liệu mới trong lúc đang "cuộn", rồi kiểm tra không có dòng nào lặp hay mất:

```java
@Test
void cuon_het_danh_sach_khong_lap_khong_mat_khi_co_don_moi() {
    // seed 95 đơn, trong đó nhiều đơn trùng created_at để thử tie-breaker
    Set<Long> seen = new HashSet<>();
    String cursor = null;
    do {
        var page = service.list(cursor, 20);
        page.items().forEach(o -> assertThat(seen.add(o.id())).as("lặp đơn %d", o.id()).isTrue());
        insertNewOrder();                                    // đơn mới chèn lên đầu, không được làm lệch trang sau
        cursor = page.nextCursor();
    } while (cursor != null);

    assertThat(seen).hasSize(95);
}
```

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Phân trang dữ liệu lớn thế nào? Offset pagination có vấn đề gì?"*

> "Offset pagination có ba vấn đề. Thứ nhất, `OFFSET N` buộc DB đọc rồi bỏ N dòng, nên trang càng sâu càng chậm, chi phí tăng tuyến tính. Thứ hai, `Page` của Spring Data chạy thêm `count(*)` ở mọi request, mà PostgreSQL phải đếm thật. Thứ ba, khi có dòng mới chèn vào hoặc dòng bị xóa trong lúc người dùng cuộn, vị trí bị lệch nên dữ liệu bị lặp hoặc mất.
>
> Với bảng lớn, em dùng keyset hay cursor pagination: client gửi lại giá trị sort của dòng cuối trang trước, query dùng `where (created_at, id) < (?, ?) order by created_at desc, id desc limit n`, kèm index `(created_at, id)`. Trang nào cũng nhanh như nhau. Phải có cột tie-breaker duy nhất như `id`, không thì sẽ bỏ sót dòng trùng giá trị. Đổi lại thì không nhảy trang được và không có tổng số trang. Nên màn hình admin cần số trang thì em vẫn dùng offset, nhưng giới hạn độ sâu và bắt buộc có bộ lọc. Còn chỗ chỉ cần 'Xem thêm' thì em dùng `Slice` để bỏ câu count.
>
> Ở dự án trước, API cho đối tác quét dữ liệu bị chậm dần đến 2 giây ở trang 10.000, và app mobile bị lặp đơn khi cuộn. Em chuyển sang cursor, mã hóa Base64 `(created_at, id)`, thêm index khớp thứ tự sort. Trang nào cũng còn dưới 1ms trong DB, và hết lặp đơn."

---

## 6. Câu hỏi đào sâu

**"Người dùng được chọn sort theo giá, theo tên... thì keyset làm thế nào?"**

> Mỗi kiểu sort là một bộ `(cột sort, id)` riêng, cần index riêng, và cursor phải ghi rõ đang sort theo gì. Khi decode, nếu cursor không khớp với kiểu sort của request thì trả về 400. Em chỉ cho phép vài kiểu sort đã có index, không cho sort theo cột bất kỳ.
>
> Cột cho phép `NULL` thì phải cẩn thận: so sánh với `NULL` không trả về true, nên những dòng có giá trị `NULL` sẽ bị bỏ sót. Phải xử lý riêng, hoặc dùng `NULLS LAST` kèm điều kiện tách riêng cho phần `NULL`, hoặc đơn giản là đặt `NOT NULL` cho cột dùng để sort.

**"Cần nút 'Trang trước' thì sao?"**

> Đảo chiều so sánh và chiều sort: lấy những dòng **lớn hơn** dòng đầu tiên của trang hiện tại, `order by created_at asc, id asc limit n`, rồi đảo ngược kết quả trong code trước khi trả về. Vì vậy API thường trả cả `prevCursor` (từ dòng đầu trang) và `nextCursor` (từ dòng cuối trang).

**"Có index trên `created_at` rồi, sao vẫn cần index `(created_at, id)`?"**

> Với điều kiện `(created_at, id) < (?, ?)` và `order by created_at desc, id desc`, index chỉ có `created_at` vẫn giúp tìm điểm bắt đầu theo `created_at`. Nhưng trong một nhóm trùng `created_at`, DB phải tự sắp xếp lại theo `id`, và planner có thể chọn kế hoạch kém hơn. Index `(created_at, id)` khớp đúng điều kiện và thứ tự sort, nên DB đọc thẳng 20 dòng, không bước `Sort` nào. Thêm `id` vào cuối index gần như không tốn thêm gì, vì nó là một cột nhỏ.

---

## 7. Ghi nhớ nhanh

- `OFFSET N` = đọc rồi bỏ N dòng: **càng sâu càng chậm**. Còn bị lặp hoặc mất dòng khi dữ liệu thay đổi trong lúc cuộn.
- `Page` chạy thêm **`count(*)`** mỗi request. Không cần tổng thì dùng **`Slice`**.
- **Keyset/cursor:** `WHERE (created_at, id) < (?, ?) ORDER BY created_at DESC, id DESC LIMIT n` + index `(created_at, id)`. Nhanh như nhau ở mọi trang.
- Bắt buộc có **tie-breaker duy nhất** (`id`). `ORDER BY`, điều kiện và index phải khớp nhau. Cẩn thận với cột `NULL`.
- Keyset không nhảy trang được: admin cần số trang thì dùng offset + giới hạn độ sâu + bộ lọc.
