---
title: "Query mất 8 giây trên bảng 5 triệu dòng"
number: 17
read_time: 11
frequency: 5
level: Mid
description: "Đọc `EXPLAIN ANALYZE`, B-Tree index hoạt động thế nào, thứ tự cột trong composite index (leftmost prefix), những lý do khiến có index mà PostgreSQL vẫn `Seq Scan`, và tạo index trên bảng lớn mà không khóa ghi."
tags:
  - postgresql
  - index
  - performance
  - sql
---

# Bài 17: Query mất 8 giây trên bảng 5 triệu dòng

> **Phần 3: Database** · Thời gian đọc: ~11 phút · Stack: Java 21, Spring Boot 3.x, Spring Data JPA, PostgreSQL
>
> **Sau bài này bạn trả lời được:** Index B-Tree hoạt động thế nào? Composite index nên xếp cột theo thứ tự nào, leftmost prefix là gì? Bạn tối ưu một query chậm theo các bước nào?

---

## 1. Bối cảnh

Màn hình **Lịch sử đơn hàng** trong app: khách chọn trạng thái (Đã giao, Đã hủy...) và xem 20 đơn mới nhất. Lúc mới ra mắt, chạy rất nhanh. Hai năm sau, bảng `orders` có khoảng **5 triệu dòng**, và Grafana báo p95 của API này là **8 giây**.

`log_min_duration_statement = 1000` của PostgreSQL ghi lại câu query:

```
LOG:  duration: 7953.214 ms  execute <unnamed>:
      select ... from orders o1_0
      where o1_0.customer_id=$1 and o1_0.status=$2
      order by o1_0.created_at desc
      fetch first $3 rows only
```

Code phía Java nhìn rất vô hại:

```java
public interface OrderRepository extends JpaRepository<Order, Long> {
    List<Order> findTop20ByCustomerIdAndStatusOrderByCreatedAtDesc(Long customerId, OrderStatus status);
}
```

Mở migration ra thì thấy bảng chỉ có 2 index: primary key `id`, và một index `idx_orders_status` trên cột `status`, do ai đó thêm vào từ năm đầu.

---

## 2. Vì sao xảy ra: không có index nào khớp với câu query

### Đọc `EXPLAIN ANALYZE` trước, đừng đoán

```sql
EXPLAIN (ANALYZE, BUFFERS)
select * from orders
where customer_id = 42 and status = 'DELIVERED'
order by created_at desc
limit 20;
```

Kết quả (rút gọn):

```
Limit  (actual time=7950.8..7952.1 rows=20 loops=1)
  ->  Gather Merge  (actual time=7950.8..7952.0 rows=20 loops=1)
        Workers Launched: 2
        ->  Sort  (actual time=7941.2..7941.3 rows=17 loops=3)
              Sort Key: created_at DESC
              Sort Method: top-N heapsort  Memory: 30kB
              ->  Parallel Seq Scan on orders  (actual time=3.1..7938.6 rows=507 loops=3)
                    Filter: ((customer_id = 42) AND ((status)::text = 'DELIVERED'::text))
                    Rows Removed by Filter: 1666160
Execution Time: 7953.2 ms
```

Đọc từ trong ra ngoài (dòng thụt sâu nhất chạy trước):

| Dòng | Ý nghĩa |
|---|---|
| `Parallel Seq Scan on orders` | Đọc **toàn bộ bảng**, chia cho 3 tiến trình (1 chính + 2 worker) |
| `Rows Removed by Filter: 1666160` × `loops=3` | Khoảng 5 triệu dòng bị đọc rồi bỏ đi, chỉ giữ khoảng 1.500 dòng |
| `Sort ... top-N heapsort` | Sắp xếp sau khi lọc, vì dữ liệu đọc lên không theo thứ tự `created_at` |
| `Limit` | Lấy 20 dòng đầu |

Đọc 5 triệu dòng để lấy 20 dòng: đó là chỗ tốn 8 giây.

Vì sao index `idx_orders_status` không được dùng? Vì `DELIVERED` chiếm khoảng 80% bảng. Dùng index để tìm 4 triệu dòng rồi nhảy qua lại trong bảng còn chậm hơn đọc tuần tự, nên planner bỏ qua index đó, và nó chọn đúng.

### B-Tree index là gì

B-Tree là một cây đã **sắp xếp sẵn** theo giá trị của cột, các node lá nối với nhau thành một danh sách:

```
                        [ 2000 | 4000 ]                     ← root
                 /             |             \
        [ 500 | 1000 ]   [ 2500 | 3000 ]   [ 4500 | ... ]   ← node trung gian
          /    |    \
   [1..499] [500..999] [1000..1999] ⇄ ...                   ← lá: giá trị + con trỏ tới dòng (TID)
```

Với 5 triệu dòng, cây chỉ sâu khoảng 3–4 tầng. Tìm một giá trị là đi từ root xuống lá qua vài trang. Lấy một khoảng giá trị là tìm điểm đầu rồi đi ngang theo các lá, và kết quả **đã có sẵn thứ tự**.

### Composite index: sắp theo cột 1, rồi mới đến cột 2

Index trên `(customer_id, status, created_at)` được sắp như danh bạ điện thoại sắp theo (họ, tên đệm, tên):

```
customer_id │ status     │ created_at
────────────┼────────────┼─────────────────────
41          │ DELIVERED  │ 2026-11-02 ...
42          │ CANCELLED  │ 2026-10-15 ...
42          │ DELIVERED  │ 2026-08-01 ...
42          │ DELIVERED  │ 2026-11-20 ...   ┐ khách 42 + DELIVERED: nằm liền nhau,
42          │ DELIVERED  │ 2026-12-01 ...   ┘ đã sắp theo created_at
43          │ ...
```

Query `customer_id = 42 and status = 'DELIVERED' order by created_at desc limit 20`: nhảy tới khối (42, DELIVERED), đọc ngược 20 dòng là xong, không cần sort.

Nhưng nếu query chỉ có `status = 'DELIVERED'` thì index này gần như vô dụng: các dòng `DELIVERED` nằm rải rác dưới từng `customer_id`, giống như tìm mọi người tên "Anh" trong danh bạ sắp theo họ.

Quy tắc rút ra: **index chỉ giúp được khi query dùng các cột của nó từ trái sang phải (leftmost prefix), và để cột "nguyên vẹn", không bọc hàm hay ép kiểu.**

---

## 3. Cách sửa và các bẫy

### Cách sửa: index khớp với câu query

```sql
CREATE INDEX CONCURRENTLY idx_orders_customer_status_created
    ON orders (customer_id, status, created_at);
```

Thứ tự cột theo một nguyên tắc đơn giản: **cột so sánh bằng (`=`) đứng trước, cột range hay sort đứng sau.**

| Thứ tự | Có dùng được cho query trên không |
|---|---|
| `(customer_id, status, created_at)` | ✓ Tìm đúng khối, đọc sẵn theo thứ tự, không sort |
| `(customer_id, created_at)` | ✓ Gần như tốt: đọc dòng của khách 42 theo thứ tự, lọc `status` trên đường đi. Index này còn phục vụ được cả query "tất cả đơn của khách" |
| `(status, customer_id, created_at)` | ✓ Cũng tìm đúng khối. Nhưng không dùng lại được cho query chỉ lọc theo `customer_id` |
| `(created_at, customer_id, status)` | ✗ Cột đầu là cột sort: phải đi ngang qua rất nhiều dòng của khách khác |

B-Tree đọc được cả hai chiều, nên `created_at` không cần khai báo `DESC`. Chỉ khi sort nhiều cột ngược chiều nhau (ví dụ `a ASC, b DESC`) thì mới phải khai báo chiều cho khớp.

> `CREATE INDEX` thường sẽ **chặn mọi lệnh ghi** (`INSERT/UPDATE/DELETE`) vào bảng cho đến khi tạo xong, mà trên 5 triệu dòng thì mất vài phút. `CONCURRENTLY` không chặn ghi, đổi lại chạy lâu hơn và **không được chạy trong transaction**. Migration Flyway/Liquibase cần cấu hình riêng cho trường hợp này (bài 21). Nếu tạo `CONCURRENTLY` thất bại giữa chừng, nó để lại một index `INVALID`, phải `DROP` rồi tạo lại.

### Bẫy 1: Bọc hàm quanh cột

```sql
-- ✗ index trên email không dùng được
where lower(email) = 'an@shop.vn'
where date(created_at) = '2026-12-01'
where created_at + interval '7 days' > now()

-- ✓ viết lại để cột đứng một mình
where created_at >= '2026-12-01' and created_at < '2026-12-02'
where created_at > now() - interval '7 days'

-- ✓ hoặc tạo index trên đúng biểu thức đó (expression index)
CREATE INDEX idx_users_lower_email ON users (lower(email));
```

Index lưu giá trị **gốc** của cột. Bọc hàm vào thì DB phải tính hàm cho từng dòng rồi mới so sánh được.

### Bẫy 2: Thiếu cột đầu của composite index

Có index `(customer_id, status, created_at)` mà query chỉ có `where status = ?`, thì như đã thấy ở mục 2, index đó gần như không dùng được.

> Từ **PostgreSQL 18**, B-Tree có *skip scan*: khi cột đầu có ít giá trị khác nhau, PostgreSQL có thể lần lượt "nhảy" qua từng giá trị của cột đầu để dùng index. Với `customer_id` có hàng triệu giá trị thì skip scan không giúp được gì. Đừng thiết kế index dựa vào tính năng này.

### Bẫy 3: `LIKE` có ký tự đại diện ở đầu

`LIKE 'abc%'` có thể dùng B-Tree. Nhưng với collation không phải `C` thì index phải tạo với operator class `varchar_pattern_ops` hoặc `text_pattern_ops`. Còn `LIKE '%abc%'` thì B-Tree không giúp được, phải dùng `pg_trgm` hoặc full-text search (bài 43).

### Bẫy 4: Cột có ít giá trị khác nhau

Index riêng trên `status` (5 giá trị) gần như vô dụng với các giá trị phổ biến, như mục 2 đã cho thấy. Nếu chỉ hay query giá trị hiếm, ví dụ tìm đơn `PENDING` để xử lý, thì dùng **partial index**:

```sql
CREATE INDEX idx_orders_pending ON orders (created_at) WHERE status = 'PENDING';
```

Index nhỏ hơn rất nhiều, và chỉ chứa đúng những dòng cần tìm.

### Thêm một bậc: covering index

Màn hình chỉ cần `id, code, total_amount`? Thêm các cột đó bằng `INCLUDE` để PostgreSQL trả kết quả ngay từ index (**Index Only Scan**), không phải đọc bảng:

```sql
CREATE INDEX CONCURRENTLY idx_orders_customer_status_created
    ON orders (customer_id, status, created_at) INCLUDE (code, total_amount);
```

Chỉ đáng làm với query rất nóng: index to hơn, và Index Only Scan chỉ hiệu quả khi `VACUUM` cập nhật visibility map thường xuyên.

---

## 4. Code sau khi sửa

Migration (chạy ngoài transaction, xem bài 21):

```sql
-- V42__idx_orders_customer_status_created.sql
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_orders_customer_status_created
    ON orders (customer_id, status, created_at);

-- Index cũ không query nào dùng được: bỏ đi để giảm chi phí ghi
DROP INDEX CONCURRENTLY IF EXISTS idx_orders_status;
```

Code Java **không cần sửa gì**. Đó là điểm hay của index: sửa ở DB, mọi query khớp đều được hưởng.

```java
List<Order> findTop20ByCustomerIdAndStatusOrderByCreatedAtDesc(Long customerId, OrderStatus status);
```

> Không dùng `@Table(indexes = ...)` để tạo index ở production. Annotation đó chỉ có tác dụng khi Hibernate tự sinh schema (`ddl-auto`), không thay được migration.

### Kiểm chứng bằng `EXPLAIN` và số liệu thật

```
Limit  (actual time=0.041..0.112 rows=20 loops=1)
  ->  Index Scan Backward using idx_orders_customer_status_created on orders
        (actual time=0.040..0.108 rows=20 loops=1)
        Index Cond: ((customer_id = 42) AND ((status)::text = 'DELIVERED'::text))
Execution Time: 0.135 ms
```

Không còn `Seq Scan`, cũng không còn `Sort`: `Index Scan Backward` đọc thẳng 20 dòng mới nhất. Thời gian từ khoảng 8 giây xuống dưới 1ms. p95 của API, tính cả mạng và serialize, còn khoảng 30ms.

Theo dõi tiếp bằng `pg_stat_statements` (cần bật extension):

```sql
select calls, round(mean_exec_time::numeric, 2) as mean_ms, query
from pg_stat_statements
order by total_exec_time desc
limit 10;
```

Và định kỳ tìm index không ai dùng, vì index nào cũng làm chậm lệnh ghi:

```sql
select relname as table_name, indexrelname as index_name, idx_scan,
       pg_size_pretty(pg_relation_size(indexrelid)) as size
from pg_stat_user_indexes
where idx_scan = 0
order by pg_relation_size(indexrelid) desc;
```

> `idx_scan = 0` chỉ có ý nghĩa nếu thống kê đã được thu thập đủ lâu, và phải kiểm tra trên **mọi** replica có nhận query. Index phục vụ unique constraint thì không được xóa, dù `idx_scan = 0`.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Bạn có một query chậm, bạn xử lý thế nào? Index hoạt động ra sao?"*

> "Đầu tiên em tìm đúng query chậm, qua slow query log hoặc `pg_stat_statements`, rồi chạy `EXPLAIN (ANALYZE, BUFFERS)` với tham số thật. Em xem có `Seq Scan` trên bảng lớn không, `Rows Removed by Filter` nhiều không, có bước `Sort` tốn kém không, và số dòng ước lượng có lệch nhiều so với thực tế không.
>
> Index B-Tree là cây đã sắp xếp theo giá trị cột, nên tìm một giá trị hay một khoảng chỉ mất vài lần đọc trang, và kết quả có sẵn thứ tự. Với composite index, dữ liệu sắp theo cột đầu rồi mới đến cột sau, nên query phải dùng các cột từ trái sang phải, gọi là leftmost prefix. Em xếp cột so sánh bằng trước, cột range hoặc sort sau. Em cũng tránh bọc hàm quanh cột, hoặc tạo expression index nếu buộc phải bọc.
>
> Ví dụ ở dự án trước, API lịch sử đơn hàng lọc theo khách và trạng thái, sort theo ngày tạo, mất 8 giây trên bảng 5 triệu dòng vì đang `Seq Scan`. Em tạo index `(customer_id, status, created_at)` bằng `CREATE INDEX CONCURRENTLY` để không khóa ghi. Query còn dưới 1ms và không cần sort nữa. Em cũng xóa index cũ trên `status`, vì cột đó ít giá trị khác nhau nên planner không dùng."

---

## 6. Câu hỏi đào sâu

**"Vậy cứ thêm index cho mọi cột hay lọc là được?"**

> Không. Mỗi index là một cấu trúc phải cập nhật mỗi lần `INSERT`, `DELETE`, và mỗi lần `UPDATE` cột nằm trong index. Bảng ghi nhiều mà có 10 index thì ghi chậm đi rõ rệt và tốn thêm nhiều dung lượng. Với PostgreSQL còn một điểm nữa: `UPDATE` mà không đổi cột nào nằm trong index thì có thể được tối ưu thành HOT update (không phải sửa index), thêm index lên cột hay bị update là mất cơ hội đó.
>
> Em chỉ thêm index cho query thật sự chạy nhiều hoặc chậm, ưu tiên composite index dùng chung được cho nhiều query, và định kỳ xóa index có `idx_scan = 0`.

**"Có index rồi mà `EXPLAIN` vẫn ra `Seq Scan`, vì sao?"**

> Có mấy lý do hay gặp. Thứ nhất, điều kiện khớp quá nhiều dòng, ví dụ trạng thái chiếm 80% bảng: đọc tuần tự thật sự rẻ hơn, planner chọn đúng. Thứ hai, bảng còn nhỏ. Thứ ba, query không dùng được index: thiếu cột đầu, bọc hàm, hoặc kiểu dữ liệu không khớp nên cột bị ép kiểu. Thứ tư, thống kê đã cũ, sau khi import lớn chưa `ANALYZE`, nên planner ước lượng sai số dòng. Dấu hiệu là `rows=` ước lượng lệch rất xa `actual rows`.
>
> Em kiểm tra theo đúng thứ tự đó. Em không dùng mẹo kiểu `SET enable_seqscan = off` ở production, chỉ dùng nó lúc debug để xem với index thì kế hoạch trông thế nào.

**"Index trên `(a, b)` dùng được cho những query nào?"**

> Dùng tốt cho `where a = ?`, `where a = ? and b = ?`, `where a = ? and b > ?`, `where a = ? order by b`. Dùng được, nhưng kém hơn, cho `where a > ? and b = ?`: điều kiện range trên `a` làm `b` chỉ còn là bộ lọc trên đường đi, không còn là điểm nhảy. Với `where b = ?` thì gần như không dùng được. Từ PostgreSQL 18 có skip scan, nhưng chỉ có ích khi `a` có ít giá trị khác nhau. Thứ tự các điều kiện viết trong `WHERE` thì không quan trọng, planner tự sắp lại.

---

## 7. Ghi nhớ nhanh

- Query chậm: **`EXPLAIN (ANALYZE, BUFFERS)`** trước. Chú ý `Seq Scan` trên bảng lớn, `Rows Removed by Filter`, `Sort`, và `rows` ước lượng lệch nhiều so với `actual`.
- B-Tree = cây đã sắp xếp: tìm nhanh, đọc theo khoảng, có sẵn thứ tự (không cần `Sort`).
- Composite index: **leftmost prefix**. Cột `=` trước, cột range hoặc sort sau.
- Index không dùng được khi: bọc hàm hay ép kiểu cột, thiếu cột đầu, `LIKE '%x'`, hoặc điều kiện khớp quá nhiều dòng.
- Bảng lớn thì dùng `CREATE INDEX CONCURRENTLY` (không khóa ghi, chạy ngoài transaction). Index có cái giá của nó: định kỳ xóa index không dùng (`idx_scan = 0`).
