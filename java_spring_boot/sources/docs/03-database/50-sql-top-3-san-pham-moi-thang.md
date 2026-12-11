---
title: "Viết SQL tại chỗ: top 3 sản phẩm bán chạy mỗi tháng"
number: 50
read_time: 10
frequency: 4
level: Mid
description: "Bài live coding SQL hay gặp nhất: vì sao `ORDER BY ... LIMIT 3` cho ra kết quả sai, thứ tự thực thi của SQL, `WHERE` vs `HAVING`, CTE, và chọn `ROW_NUMBER`, `RANK` hay `DENSE_RANK` khi có đồng hạng."
tags:
  - sql
  - postgresql
  - window-function
---

# Bài 50: Viết SQL tại chỗ: top 3 sản phẩm bán chạy mỗi tháng

> **Phần 3: Database** · Thời gian đọc: ~10 phút · Stack: PostgreSQL (cú pháp chuẩn, chạy được trên MySQL 8 với vài thay đổi nhỏ), Spring Data JPA
>
> **Sau bài này bạn trả lời được:** Lấy top N trong từng nhóm thế nào? `WHERE` khác `HAVING` ra sao? `ROW_NUMBER`, `RANK`, `DENSE_RANK` khác nhau thế nào? Window function khác `GROUP BY` ở đâu?

---

## 1. Bối cảnh

Vòng phỏng vấn kỹ thuật. Interviewer chia sẻ màn hình, đưa ra schema:

```sql
orders      (id, customer_id, status, created_at)                 -- status: PENDING, PAID, DELIVERED, CANCELLED
order_items (id, order_id, product_id, quantity, unit_price)      -- unit_price: giá tại thời điểm mua
products    (id, name, category_id, price)                        -- price: giá hiện tại
```

> "Viết giúp anh một câu SQL: **mỗi tháng trong năm 2026, 3 sản phẩm có doanh thu cao nhất** là gì. Chỉ tính đơn đã giao."

Rất nhiều ứng viên viết ngay trong 2 phút:

```sql
select date_trunc('month', o.created_at) as month,
       p.name,
       sum(oi.quantity * p.price)        as revenue
from orders o
join order_items oi on oi.order_id = o.id
join products p     on p.id = oi.product_id
where o.status = 'DELIVERED'
  and extract(year from o.created_at) = 2026
group by month, p.name
order by revenue desc
limit 3;
```

Chạy được, ra kết quả, nhìn qua thấy hợp lý. Nhưng câu này **sai ở 3 chỗ**, và interviewer chờ đúng 3 chỗ đó.

---

## 2. Vì sao sai: `LIMIT` áp dụng cho cả kết quả, không phải cho từng nhóm

Ba lỗi:

1. **`LIMIT 3` lấy 3 dòng của cả năm**, không phải 3 dòng mỗi tháng. Kết quả là 3 cặp (tháng, sản phẩm) có doanh thu cao nhất, nhiều khả năng đều rơi vào tháng 11 và 12.
2. **`p.price` là giá hiện tại.** Doanh thu phải tính bằng `oi.unit_price`, giá lúc khách mua. Sản phẩm vừa tăng giá sẽ có doanh thu "ảo".
3. **`group by p.name`**: hai sản phẩm khác nhau trùng tên sẽ bị gộp làm một. Phải group theo `p.id`.

Muốn "top N **trong từng nhóm**" thì cần một con số thứ hạng được tính **riêng cho mỗi tháng**. Đó là việc của window function.

### Thứ tự thực thi của SQL

Phải nắm chỗ này mới hiểu vì sao lời giải phải có 2 tầng:

```
1. FROM / JOIN      ghép bảng
2. WHERE            lọc DÒNG            ← chưa có sum(), chưa có rank
3. GROUP BY         gom nhóm
4. HAVING           lọc NHÓM            ← dùng được sum(), count()
5. SELECT           tính cột, tính WINDOW FUNCTION (rank...)
6. ORDER BY
7. LIMIT
```

Window function tính ở bước 5, sau `WHERE` và `HAVING`. Vì vậy **không thể** viết `where rank <= 3` trong cùng câu query. Phải tính rank ở một tầng, rồi lọc ở tầng ngoài.

Quy tắc rút ra: **top N mỗi nhóm = tính tổng bằng `GROUP BY`, xếp hạng bằng window function `PARTITION BY` nhóm, rồi lọc thứ hạng ở query bên ngoài.**

---

## 3. Viết từng bước

Ở buổi phỏng vấn, đừng viết cả câu một lần. Viết từng tầng, chạy được từng tầng, vừa viết vừa nói.

### Bước 0: Hỏi lại trước khi viết

Interviewer thường cố tình nói thiếu. Hỏi lại 3 câu là ghi điểm ngay:

- "Bán chạy" là theo **doanh thu** hay theo **số lượng**?
- Hai sản phẩm **bằng doanh thu** ở hạng 3 thì lấy cả hai hay chỉ một?
- Tháng tính theo **giờ Việt Nam** hay UTC? Đơn lúc 3h sáng ngày 1/2 giờ Việt Nam là 20h ngày 31/1 theo UTC: cắt tháng theo UTC thì đơn này bị tính vào tháng 1 (bài 46).

### Bước 1: Doanh thu theo (tháng, sản phẩm)

```sql
select date_trunc('month', o.created_at at time zone 'Asia/Ho_Chi_Minh') as month,
       oi.product_id,
       sum(oi.quantity * oi.unit_price)                                as revenue
from orders o
join order_items oi on oi.order_id = o.id
where o.status = 'DELIVERED'
  and o.created_at >= timestamptz '2026-01-01 00:00 Asia/Ho_Chi_Minh'
  and o.created_at <  timestamptz '2027-01-01 00:00 Asia/Ho_Chi_Minh'
group by 1, 2
```

- Lọc năm bằng **khoảng thời gian**, không dùng `extract(year from created_at)`: bọc hàm quanh cột làm mất index (bài 17).
- `at time zone` chuyển `timestamptz` sang giờ Việt Nam **trước khi** cắt theo tháng.
- Chưa cần join `products`: lấy tên sau, khi đã lọc xong, để join ít dòng hơn.

### `WHERE` hay `HAVING`?

Nếu đề bài thêm "chỉ xét sản phẩm có doanh thu trong tháng từ 10 triệu trở lên":

```sql
having sum(oi.quantity * oi.unit_price) >= 10000000
```

`WHERE` lọc **từng dòng** trước khi gom nhóm, nên không biết tổng là bao nhiêu. `HAVING` lọc **từng nhóm** sau khi đã có tổng. Điều kiện nào lọc được ở `WHERE` thì nên để ở `WHERE`: bỏ dòng càng sớm thì gom nhóm càng nhẹ.

### Bước 2: Xếp hạng trong từng tháng

```sql
with monthly as ( ...câu ở bước 1... )
select month, product_id, revenue,
       dense_rank() over (partition by month order by revenue desc) as rnk
from monthly
```

`partition by month` có nghĩa là "đếm thứ hạng lại từ 1 cho mỗi tháng". Khác với `GROUP BY`, window function **không gộp dòng**: mỗi (tháng, sản phẩm) vẫn là một dòng, chỉ có thêm cột `rnk`.

### `ROW_NUMBER`, `RANK` hay `DENSE_RANK`?

Doanh thu trong một tháng là 100, 90, 90, 80:

| Doanh thu | `ROW_NUMBER()` | `RANK()` | `DENSE_RANK()` |
|---|---|---|---|
| 100 | 1 | 1 | 1 |
| 90 | 2 | 2 | 2 |
| 90 | 3 | 2 | 2 |
| 80 | 4 | **4** | **3** |
| Lọc `<= 3` lấy | 3 dòng, bỏ ngẫu nhiên một bên đồng hạng | 3 dòng (100, 90, 90) | **4 dòng** (100, 90, 90, 80) |

- `ROW_NUMBER`: luôn đúng N dòng. Dùng khi cần **đúng N** (hiện 3 ô trên giao diện). Nhớ thêm tiêu chí phụ vào `order by` (ví dụ `product_id`) để kết quả không đổi giữa các lần chạy.
- `RANK`: đồng hạng thì cùng thứ hạng, và **nhảy cóc** hạng tiếp theo (giống bảng xếp hạng thể thao).
- `DENSE_RANK`: đồng hạng thì cùng thứ hạng, **không nhảy cóc**. Dùng khi đề là "3 **mức** doanh thu cao nhất".

Chọn cái nào là tùy câu trả lời của interviewer ở bước 0, và **nói rõ lý do chọn** quan trọng hơn chọn đúng.

### Bước 3: Lọc thứ hạng ở tầng ngoài, lấy tên

```sql
select r.month, p.name, r.revenue, r.rnk
from ranked r
join products p on p.id = r.product_id
where r.rnk <= 3
order by r.month, r.rnk;
```

> PostgreSQL có `DISTINCT ON`: `select distinct on (month) ... order by month, revenue desc` lấy **top 1** mỗi nhóm rất gọn, nhưng không lấy được top 3. Còn `FETCH FIRST 3 ROWS WITH TIES` (từ PostgreSQL 13) giữ được dòng đồng hạng, nhưng áp dụng cho cả kết quả, không phải cho từng nhóm. Biết thì nói thêm, nhưng lời giải chính nên là window function, vì chạy được trên mọi DB lớn.

---

## 4. Câu SQL hoàn chỉnh

```sql
with monthly as (
    select date_trunc('month', o.created_at at time zone 'Asia/Ho_Chi_Minh') as month,
           oi.product_id,
           sum(oi.quantity * oi.unit_price)                                as revenue
    from orders o
    join order_items oi on oi.order_id = o.id
    where o.status = 'DELIVERED'
      and o.created_at >= timestamptz '2026-01-01 00:00 Asia/Ho_Chi_Minh'
      and o.created_at <  timestamptz '2027-01-01 00:00 Asia/Ho_Chi_Minh'
    group by 1, 2
),
ranked as (
    select month, product_id, revenue,
           dense_rank() over (partition by month order by revenue desc) as rnk
    from monthly
)
select to_char(r.month, 'YYYY-MM') as month, p.name, r.revenue, r.rnk
from ranked r
join products p on p.id = r.product_id
where r.rnk <= 3
order by r.month, r.rnk, p.name;
```

Kết quả mẫu:

```
  month  |        name         |  revenue   | rnk
---------+---------------------+------------+-----
 2026-01 | Tai nghe X1         | 182500000  |   1
 2026-01 | Sạc nhanh 65W       | 120300000  |   2
 2026-01 | Ốp lưng Pro         |  98000000  |   3
 2026-02 | Tai nghe X1         | 150000000  |   1
 2026-02 | Cáp USB-C 2m        |  76000000  |   2
 2026-02 | Sạc nhanh 65W       |  76000000  |   2      ← đồng hạng, DENSE_RANK giữ cả hai
 2026-02 | Ốp lưng Pro         |  51200000  |   3
 ...
```

### Gọi từ Spring Boot

Query báo cáo kiểu này dùng native query và trả thẳng ra `record`, không cần entity:

```java
public record TopProductRow(String month, String name, BigDecimal revenue, int rnk) {}

@Repository
@RequiredArgsConstructor
public class ReportRepository {

    private final JdbcClient jdbc;                       // Spring 6.1+

    public List<TopProductRow> topProductsPerMonth(int year, int topN) {
        return jdbc.sql(TOP_PRODUCTS_SQL)                 // câu SQL ở trên, năm và N thành tham số
                .param("from", yearStart(year))
                .param("to", yearStart(year + 1))
                .param("topN", topN)
                .query(TopProductRow.class)              // map cột → record theo tên
                .list();
    }
}
```

### Kiểm chứng bằng bộ dữ liệu nhỏ, có cố ý tạo bẫy

Đừng chỉ chạy trên dữ liệu thật rồi thấy kết quả "trông hợp lý". Tạo một bộ dữ liệu nhỏ có đủ các trường hợp khó, rồi kiểm tra kết quả:

| Trường hợp | Kết quả mong đợi |
|---|---|
| Hai sản phẩm cùng doanh thu ở hạng 2 | Cả hai đều có `rnk = 2` |
| Sản phẩm đổi giá giữa năm | Doanh thu tính theo `unit_price` lúc mua |
| Đơn lúc 3h sáng ngày 1/2 giờ Việt Nam (tức 31/1 theo UTC) | Tính vào tháng 2 |
| Đơn `CANCELLED` giá trị rất lớn | Không xuất hiện |
| Tháng chỉ có 2 sản phẩm bán được | Trả 2 dòng, không lỗi |

Bảng lớn thì xem thêm `EXPLAIN`: điều kiện `status + created_at` cần index `(status, created_at)` hoặc `(created_at)` trên `orders` để không phải quét cả năm dữ liệu.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Lấy top 3 sản phẩm doanh thu cao nhất mỗi tháng thì viết thế nào?"*

> "Trước khi viết, em hỏi lại mấy điểm: bán chạy theo doanh thu hay số lượng, đồng hạng thì xử lý sao, tháng tính theo múi giờ nào, và chỉ tính đơn ở trạng thái nào.
>
> Sau đó em viết 3 tầng bằng CTE. Tầng 1 tính doanh thu theo tháng và sản phẩm bằng `GROUP BY`, dùng `unit_price` trong `order_items` vì đó là giá lúc mua, và lọc năm bằng khoảng thời gian để còn dùng được index. Tầng 2 xếp hạng trong từng tháng bằng `DENSE_RANK() OVER (PARTITION BY month ORDER BY revenue DESC)`. Tầng 3 lọc `rnk <= 3` rồi mới join lấy tên sản phẩm.
>
> Phải tách tầng vì window function được tính sau `WHERE` và `HAVING`, nên không lọc trực tiếp trên nó được. Còn `ORDER BY ... LIMIT 3` thì chỉ lấy 3 dòng của cả kết quả, không phải 3 dòng mỗi tháng. Về hàm xếp hạng: em dùng `ROW_NUMBER` nếu cần đúng 3 dòng, `RANK` hay `DENSE_RANK` nếu muốn giữ cả sản phẩm đồng hạng.
>
> Ở dự án trước, em làm báo cáo sản phẩm bán chạy cho team marketing theo đúng cấu trúc này. Lỗi đầu tiên bị phát hiện chính là tính doanh thu theo giá hiện tại, làm số liệu tháng cũ thay đổi mỗi lần sản phẩm đổi giá."

---

## 6. Câu hỏi đào sâu

**"Thêm cột so sánh doanh thu với tháng trước thì sao?"**

> Dùng `LAG`, một window function đọc giá trị của dòng **trước đó** trong cùng partition:
>
> ```sql
> select month, product_id, revenue,
>        lag(revenue) over (partition by product_id order by month) as prev_revenue,
>        round(100.0 * (revenue - lag(revenue) over (partition by product_id order by month))
>              / nullif(lag(revenue) over (partition by product_id order by month), 0), 1) as growth_pct
> from monthly;
> ```
>
> Lần này partition theo `product_id` và sắp theo `month`, vì cần tháng trước **của cùng sản phẩm**. `nullif(..., 0)` để tránh lỗi chia cho 0. Lưu ý: nếu sản phẩm không bán được tháng nào thì tháng đó không có dòng, và `LAG` sẽ so với tháng có bán gần nhất chứ không phải tháng liền trước. Muốn chính xác thì phải tạo đủ danh sách tháng bằng `generate_series` rồi `LEFT JOIN`.

**"Window function khác `GROUP BY` thế nào?"**

> `GROUP BY` **gộp** nhiều dòng thành một dòng cho mỗi nhóm, các cột chi tiết mất đi. Window function tính trên một "cửa sổ" các dòng liên quan nhưng **giữ nguyên** từng dòng. Ví dụ, `sum(revenue) over (partition by month)` đặt tổng doanh thu cả tháng cạnh từng sản phẩm, nhờ đó tính được tỷ trọng `revenue / sum(...) over (...)` trong một câu. Hai thứ dùng chung được: `GROUP BY` chạy trước, window function chạy trên kết quả đã gom nhóm, đúng như lời giải ở trên.

**"Bảng `order_items` có 200 triệu dòng, báo cáo này chạy mất 1 phút thì sao?"**

> Báo cáo theo tháng thì dữ liệu của các tháng đã qua gần như không đổi. Em sẽ không tính lại từ dữ liệu gốc mỗi lần, mà tạo bảng tổng hợp sẵn `product_monthly_revenue (month, product_id, revenue)`. Một job chạy hằng đêm cập nhật tháng hiện tại, còn các tháng cũ chỉ tính lại khi có hoàn hay hủy đơn muộn. Câu top 3 lúc đó chỉ chạy trên vài nghìn dòng. Ngoài ra, em chạy báo cáo trên read replica để không ảnh hưởng DB chính. Bài 42 nói kỹ về hướng này.

---

## 7. Ghi nhớ nhanh

- **Top N mỗi nhóm** = `GROUP BY` tính tổng → `RANK/DENSE_RANK/ROW_NUMBER() OVER (PARTITION BY nhóm ORDER BY ...)` → lọc `rnk <= N` ở **tầng ngoài** (CTE hoặc subquery).
- Thứ tự thực thi: `FROM → WHERE → GROUP BY → HAVING → SELECT (window) → ORDER BY → LIMIT`. `LIMIT` áp dụng cho **cả kết quả**.
- `WHERE` lọc dòng, `HAVING` lọc nhóm. Lọc được ở `WHERE` thì để ở `WHERE`.
- `ROW_NUMBER` luôn đúng N dòng. `RANK` đồng hạng thì nhảy cóc (1,2,2,4). `DENSE_RANK` đồng hạng không nhảy cóc (1,2,2,3).
- Ghi điểm: **hỏi lại đề** (doanh thu hay số lượng, đồng hạng, múi giờ), dùng **giá lúc mua**, group theo **id**, lọc thời gian bằng **khoảng**.
