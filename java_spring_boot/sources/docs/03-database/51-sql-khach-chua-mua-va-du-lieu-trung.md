---
title: "Viết SQL tại chỗ: khách chưa từng mua hàng và email bị trùng"
number: 51
read_time: 10
frequency: 4
level: Mid
description: "Vì sao `NOT IN` trả về 0 dòng khi subquery có `NULL`, các loại JOIN và anti-join, bẫy đặt điều kiện của `LEFT JOIN` vào `WHERE`, tìm và xóa dữ liệu trùng an toàn, self join."
tags:
  - sql
  - postgresql
---

# Bài 51: Viết SQL tại chỗ: khách chưa từng mua hàng và email bị trùng

> **Phần 3: Database** · Thời gian đọc: ~10 phút · Stack: PostgreSQL (cú pháp chuẩn, phần lớn chạy được trên MySQL 8)
>
> **Sau bài này bạn trả lời được:** `NOT IN` khác `NOT EXISTS` thế nào, vì sao `NOT IN` gặp `NULL` lại sai? Các loại JOIN khác nhau ra sao? Tìm và xóa dữ liệu trùng thế nào cho an toàn?

---

## 1. Bối cảnh

Vòng phỏng vấn SQL, schema:

```sql
customers (id, email, full_name, referred_by, created_at)   -- referred_by: id của khách đã giới thiệu
orders    (id, customer_id, status, total_amount, created_at)
```

Interviewer hỏi liên tiếp 3 câu.

**Câu 1:** *"Liệt kê những khách chưa từng đặt đơn nào."*

Ứng viên viết ngay:

```sql
select * from customers
where id not in (select customer_id from orders);
```

Chạy trên DB mẫu của interviewer: **0 dòng**. Trong khi rõ ràng có khách mới đăng ký, chưa mua gì.

Interviewer mỉm cười: *"Em giải thích được vì sao không?"*

Bí mật nằm ở một dòng mà ứng viên không để ý: hệ thống cho phép **khách vãng lai** đặt hàng không cần tài khoản, nên có những đơn mà `orders.customer_id` là `NULL`.

**Câu 2:** *"Tìm các email bị đăng ký trùng (không phân biệt hoa thường), rồi xóa bản trùng, giữ lại tài khoản cũ nhất."*

**Câu 3:** *"Mỗi khách kèm tên người đã giới thiệu họ, và mỗi người đã giới thiệu được bao nhiêu khách."*

---

## 2. Vì sao `NOT IN` trả về 0 dòng: logic 3 giá trị của SQL

SQL không chỉ có `TRUE` và `FALSE`, mà còn có `UNKNOWN`. Mọi phép so sánh với `NULL` đều cho ra `UNKNOWN`, kể cả `NULL = NULL`.

`id NOT IN (1, 2, NULL)` thực chất là:

```
id <> 1  AND  id <> 2  AND  id <> NULL
                              └─ luôn là UNKNOWN
```

Với khách `id = 5`: `TRUE AND TRUE AND UNKNOWN` = **`UNKNOWN`**. Mà `WHERE` chỉ giữ dòng có điều kiện là `TRUE`. Vậy là mọi khách đều bị loại, chỉ vì **một** đơn có `customer_id` là `NULL`.

`NOT EXISTS` thì khác. Nó hỏi "có tồn tại dòng nào khớp không", và câu trả lời luôn là `TRUE` hoặc `FALSE`:

```sql
select c.* from customers c
where not exists (select 1 from orders o where o.customer_id = c.id);
```

Đơn có `customer_id` là `NULL` không khớp với khách nào, nên chỉ đơn giản là bị bỏ qua.

Quy tắc rút ra: **không dùng `NOT IN` với subquery. Dùng `NOT EXISTS`.** `NOT IN` chỉ an toàn với danh sách hằng số bạn tự viết, hoặc khi cột chắc chắn `NOT NULL`. Mà "chắc chắn" hôm nay chưa chắc còn đúng sau lần migration tới.

---

## 3. Lời giải và các bẫy

### Câu 1: ba cách viết anti-join

```sql
-- ✓ NOT EXISTS: rõ nghĩa nhất, đúng với NULL
select c.* from customers c
where not exists (select 1 from orders o where o.customer_id = c.id);

-- ✓ LEFT JOIN ... IS NULL: tương đương
select c.* from customers c
left join orders o on o.customer_id = c.id
where o.id is null;

-- ✗ NOT IN: sai nếu subquery có NULL
select * from customers where id not in (select customer_id from orders);
```

| Cách | Đúng khi có `NULL` | Kế hoạch thực thi trên PostgreSQL |
|---|---|---|
| `NOT EXISTS` | ✓ | `Hash Anti Join`, hiệu quả |
| `LEFT JOIN ... IS NULL` | ✓ | Thường cũng là `Hash Anti Join` |
| `NOT IN (subquery)` | ✗ | Không thành anti join được (vì ngữ nghĩa `NULL`). Subquery lớn không vừa bộ nhớ để hash thì có thể chậm khủng khiếp |

Để ý `LEFT JOIN ... IS NULL` phải kiểm tra **cột không bao giờ `NULL` của bảng bên phải** (`o.id`, khóa chính). Kiểm tra một cột nullable như `o.status is null` sẽ lẫn cả những đơn có thật nhưng `status` bị `NULL`.

### Các loại JOIN, trong một hình

```
customers          orders
  A ─────────────── đơn của A
  B ─────────────── đơn của B
  C   (chưa mua)
                    đơn vãng lai (customer_id NULL)

INNER JOIN                     → A, B                    (chỉ những cặp khớp)
LEFT JOIN  (customers bên trái) → A, B, C (C có cột đơn = NULL)
RIGHT JOIN                     → A, B, đơn vãng lai
FULL JOIN                      → A, B, C, đơn vãng lai
LEFT JOIN ... WHERE o.id IS NULL → C                     (anti join)
```

### Bẫy: điều kiện của bảng bên phải đặt vào `WHERE`

Đề mở rộng: *"Liệt kê mọi khách, kèm số đơn đã giao của họ (khách chưa có đơn thì hiện 0)."*

```sql
-- ✗ Khách chưa có đơn đã giao BIẾN MẤT khỏi kết quả
select c.id, c.full_name, count(o.id) as delivered
from customers c
left join orders o on o.customer_id = c.id
where o.status = 'DELIVERED'
group by c.id, c.full_name;

-- ✓ Điều kiện của bảng bên phải phải nằm trong ON
select c.id, c.full_name, count(o.id) as delivered
from customers c
left join orders o on o.customer_id = c.id and o.status = 'DELIVERED'
group by c.id, c.full_name;
```

Khách chưa có đơn đã giao có `o.status` là `NULL` sau `LEFT JOIN`. `WHERE o.status = 'DELIVERED'` ra `UNKNOWN`, và dòng đó bị loại: `LEFT JOIN` âm thầm thành `INNER JOIN`.

Bẫy nhỏ thứ hai nằm ở `count(o.id)` và `count(*)`. Khách không có đơn vẫn có **1 dòng** sau `LEFT JOIN` (các cột đơn là `NULL`). `count(*)` đếm dòng nên ra 1. `count(o.id)` bỏ qua `NULL` nên ra 0, đúng như đề yêu cầu.

### Câu 2: tìm và xóa dữ liệu trùng

**Tìm** các email trùng:

```sql
select lower(email) as email_key, count(*) as cnt, array_agg(id order by id) as ids
from customers
group by lower(email)
having count(*) > 1;
```

**Xem** từng dòng trùng, đánh dấu dòng nào giữ, dòng nào bỏ (window function, bài 50):

```sql
select id, email, created_at,
       row_number() over (partition by lower(email) order by created_at, id) as rn   -- rn = 1: giữ lại
from customers;
```

**Xóa** bản trùng, giữ tài khoản cũ nhất:

```sql
with ranked as (
    select id, row_number() over (partition by lower(email) order by created_at, id) as rn
    from customers
)
delete from customers c
using ranked r
where c.id = r.id and r.rn > 1;
```

Ở buổi phỏng vấn, viết được câu `DELETE` là đủ điểm. Nhưng nói thêm mấy ý dưới đây sẽ cho thấy bạn đã từng làm thật ở production:

> 1. **Không xóa ngay được:** các tài khoản trùng có thể đã có đơn hàng. Phải **gộp** trước, chuyển `orders.customer_id` của bản trùng sang tài khoản được giữ lại, rồi mới xóa. Nếu không, `DELETE` sẽ bị foreign key chặn, hoặc tệ hơn là xóa dây chuyền mất đơn hàng của khách.
> 2. **Chặn tái phát:** `CREATE UNIQUE INDEX CONCURRENTLY uq_customers_email_lower ON customers (lower(email));` Đây là expression index (bài 17). Không có index này thì chỉ một tuần sau dữ liệu lại trùng.
> 3. **Bảng lớn thì xóa theo batch**, và chạy thử bằng `SELECT` trên đúng điều kiện đó trước.

### Câu 3: self join

Bảng tự join với chính nó, dùng 2 alias:

```sql
-- Mỗi khách kèm tên người giới thiệu (LEFT JOIN: khách tự đăng ký vẫn hiện)
select c.id, c.full_name, r.full_name as referrer_name
from customers c
left join customers r on r.id = c.referred_by;

-- Mỗi người đã giới thiệu được bao nhiêu khách, kể cả người chưa giới thiệu ai
select r.id, r.full_name, count(c.id) as referred_count
from customers r
left join customers c on c.referred_by = r.id
group by r.id, r.full_name
order by referred_count desc;
```

Hai câu nhìn giống nhau nhưng **chiều join ngược nhau**. Bên trái của `LEFT JOIN` là bảng mà bạn muốn giữ **mọi dòng**: câu đầu giữ mọi khách, câu sau giữ mọi người có thể là người giới thiệu.

---

## 4. Tổng hợp lời giải

```sql
-- 1. Khách chưa từng đặt đơn
select c.id, c.email, c.full_name
from customers c
where not exists (select 1 from orders o where o.customer_id = c.id);

-- 2a. Email trùng
select lower(email) as email_key, count(*) as cnt, array_agg(id order by id) as ids
from customers
group by lower(email)
having count(*) > 1;

-- 2b. Xóa bản trùng, giữ bản cũ nhất (sau khi đã gộp đơn hàng sang bản được giữ)
with ranked as (
    select id, row_number() over (partition by lower(email) order by created_at, id) as rn
    from customers
)
delete from customers c using ranked r
where c.id = r.id and r.rn > 1;

-- 3. Khách kèm người giới thiệu
select c.id, c.full_name, r.full_name as referrer_name
from customers c
left join customers r on r.id = c.referred_by;
```

Với Spring Data JPA, câu 1 có thể viết bằng method sinh từ tên nếu entity có quan hệ `@OneToMany orders`:

```java
List<Customer> findByOrdersIsEmpty();    // Hibernate sinh: where not exists (select 1 from orders ...)
```

Viết xong vẫn bật log SQL để xem câu thật là `not exists` hay `not in`. Đừng tin cái tên method.

### Kiểm chứng bằng dữ liệu có bẫy

```sql
insert into customers (id, email, full_name, referred_by) values
  (1, 'an@shop.vn',  'An',   null),
  (2, 'binh@shop.vn','Bình', 1),
  (3, 'AN@shop.vn',  'An 2', 1),      -- trùng email với id 1, khác hoa thường
  (4, 'chi@shop.vn', 'Chi',  null);   -- chưa mua gì
insert into orders (id, customer_id, status) values
  (10, 1,    'DELIVERED'),
  (11, 2,    'CANCELLED'),
  (12, null, 'DELIVERED');            -- đơn vãng lai: cái bẫy của NOT IN
```

| Query | Kết quả đúng |
|---|---|
| Câu 1 bằng `NOT IN` | 0 dòng ✗ |
| Câu 1 bằng `NOT EXISTS` | id 3, 4 ✓ |
| Số đơn đã giao, điều kiện đặt trong `WHERE` | Chỉ có An ✗ |
| Số đơn đã giao, điều kiện đặt trong `ON` | An 1, Bình 0, An 2 0, Chi 0 ✓ |
| Email trùng | `an@shop.vn` → [1, 3] ✓ |
| Số người được giới thiệu | An 2, còn lại 0 ✓ |

`EXPLAIN` câu 1 với `NOT EXISTS` sẽ thấy `Hash Anti Join`, và cần index trên `orders.customer_id` để bảng lớn vẫn chạy nhanh. Foreign key **không tự tạo** index cho cột phía con trên PostgreSQL.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Tìm khách hàng chưa từng mua hàng. `NOT IN` và `NOT EXISTS` khác nhau thế nào?"*

> "Em dùng `NOT EXISTS`, hoặc `LEFT JOIN orders` rồi lọc `o.id IS NULL`. Không dùng `NOT IN` với subquery, vì SQL có logic 3 giá trị: chỉ cần subquery trả về một giá trị `NULL`, ví dụ đơn của khách vãng lai, thì `id NOT IN (...)` thành `UNKNOWN` cho mọi dòng, và query trả về rỗng mà không báo lỗi gì. `NOT EXISTS` chỉ trả `TRUE` hoặc `FALSE` nên không bị. Trên PostgreSQL, `NOT EXISTS` còn được tối ưu thành `Hash Anti Join`, còn `NOT IN` thì không.
>
> Một bẫy nữa với `LEFT JOIN` là đặt điều kiện của bảng bên phải vào `WHERE`, làm nó thành `INNER JOIN`, nên điều kiện đó phải nằm trong `ON`. Khi đếm thì dùng `count(cột của bảng phải)`, không dùng `count(*)`.
>
> Ở dự án trước, một báo cáo 'khách chưa mua hàng' cho team marketing tự nhiên trả về rỗng sau khi bọn em mở tính năng đặt hàng không cần tài khoản. Nguyên nhân đúng là `NOT IN` gặp `customer_id` bị `NULL`. Em đổi sang `NOT EXISTS`, và rà lại toàn bộ code để thay các chỗ `NOT IN (subquery)` còn lại."

---

## 6. Câu hỏi đào sâu

**"`NOT EXISTS` và `LEFT JOIN ... IS NULL`, cái nào nhanh hơn?"**

> Trên PostgreSQL thì planner thường biến cả hai thành cùng một kế hoạch `Anti Join`, nên tốc độ gần như như nhau. Em chọn `NOT EXISTS` vì đọc là hiểu ý đồ ngay, "không tồn tại đơn nào", và không có rủi ro nhân dòng nếu sau này ai đó thêm cột vào `SELECT`. Muốn biết chắc trên một DB và một bộ dữ liệu cụ thể thì xem `EXPLAIN ANALYZE`, đừng tin vào kinh nghiệm truyền miệng.

**"Tìm khách có mua trong tháng 11 nhưng không mua gì trong tháng 12?"**

> Dùng `EXISTS` cho vế có và `NOT EXISTS` cho vế không:
>
> ```sql
> select c.* from customers c
> where exists (select 1 from orders o where o.customer_id = c.id
>               and o.created_at >= '2026-11-01' and o.created_at < '2026-12-01')
>   and not exists (select 1 from orders o where o.customer_id = c.id
>               and o.created_at >= '2026-12-01' and o.created_at < '2027-01-01');
> ```
>
> Cũng viết được bằng `EXCEPT`: tập `customer_id` của tháng 11 `EXCEPT` tập của tháng 12. Cách này gọn, nhưng `EXCEPT` coi `NULL` là bằng nhau, nên phải lọc `customer_id is not null` để không lẫn đơn vãng lai.

**"`UNION` khác `UNION ALL` thế nào?"**

> `UNION` loại bỏ dòng trùng giữa các tập, nên phải sort hoặc hash toàn bộ kết quả. `UNION ALL` nối thẳng các tập, không loại trùng, nên nhanh hơn. Em mặc định dùng `UNION ALL`, chỉ dùng `UNION` khi thật sự cần loại trùng, vì `UNION` trên tập lớn là một bước tốn kém mà nhiều người viết theo thói quen.

---

## 7. Ghi nhớ nhanh

- **`NOT IN (subquery)` + một `NULL` = 0 dòng**, do logic 3 giá trị. Dùng **`NOT EXISTS`** hoặc `LEFT JOIN ... WHERE right.id IS NULL`.
- `LEFT JOIN`: điều kiện của bảng bên phải để trong **`ON`**. Để trong `WHERE` là thành `INNER JOIN`. Đếm bằng `count(right.id)`, không dùng `count(*)`.
- Tìm trùng: `GROUP BY ... HAVING count(*) > 1`. Đánh dấu bản trùng bằng `ROW_NUMBER() OVER (PARTITION BY ...)`.
- Xóa trùng ở production: **gộp dữ liệu liên quan trước**, xóa theo batch, rồi tạo **unique index** để chặn tái phát.
- Self join: 2 alias cho cùng một bảng. Bảng bên trái `LEFT JOIN` là bảng muốn **giữ mọi dòng**.
