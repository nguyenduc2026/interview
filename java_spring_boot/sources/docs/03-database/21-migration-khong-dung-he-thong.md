---
title: "Một migration đổi tên cột làm cả hệ thống đứng 4 phút"
number: 21
read_time: 12
frequency: 4
level: Mid–Senior
description: "Vì sao DDL \"chạy trong 1ms\" vẫn làm treo cả bảng (hàng đợi lock), vì sao đổi tên cột làm vỡ rolling deploy, và cách đổi schema bảng lớn không downtime: expand–contract, `lock_timeout`, backfill theo batch, thêm `NOT NULL` an toàn."
tags:
  - postgresql
  - migration
  - flyway
  - deploy
---

# Bài 21: Một migration đổi tên cột làm cả hệ thống đứng 4 phút

> **Phần 3: Database** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Flyway, PostgreSQL, Kubernetes (rolling update)
>
> **Sau bài này bạn trả lời được:** Thay đổi schema của bảng lớn mà không dừng hệ thống thế nào? Expand–contract là gì? Vì sao một câu `ALTER TABLE` rất nhanh vẫn có thể làm treo cả bảng?

---

## 1. Bối cảnh

Product yêu cầu đổi `orders.customer_name` thành `recipient_name`, vì người nhận hàng không nhất thiết là người đặt. Một bạn dev viết migration Flyway rất gọn:

```sql
-- V57__rename_customer_name.sql
ALTER TABLE orders RENAME COLUMN customer_name TO recipient_name;
```

```java
@Column(name = "recipient_name")     // đổi theo trong entity
private String recipientName;
```

Ở staging chạy mất 3ms. Deploy lên production lúc 10 giờ sáng, Kubernetes làm rolling update 6 pod. Trong 4 phút sau đó:

1. **Mọi API đụng tới bảng `orders` đều treo.** Kể cả xem đơn và tạo đơn, không riêng API nào.
2. Khi hết treo, các pod **phiên bản cũ** còn đang chạy bắt đầu lỗi hàng loạt:

```
org.postgresql.util.PSQLException: ERROR: column o1_0.customer_name does not exist
```

3. Một số pod mới bị Kubernetes restart giữa chừng, vì không qua được liveness probe trong lúc chờ Flyway.

Một câu SQL 3ms gây ra 2 sự cố khác nhau. Ta đi qua từng cái.

---

## 2. Vì sao xảy ra

### Sự cố 1: câu DDL nhanh nhưng phải xếp hàng chờ lock

`ALTER TABLE` gần như dạng nào cũng cần khóa `ACCESS EXCLUSIVE`, loại khóa mạnh nhất: trong lúc giữ khóa, không ai được đọc hay ghi bảng đó. Đổi tên cột chỉ sửa metadata nên giữ khóa rất ngắn. Vấn đề là nó phải **chờ** để lấy được khóa.

Đúng lúc đó, một query báo cáo đang chạy `SELECT` trên `orders` được 3 phút:

```
10:00:00  Query báo cáo (SELECT ... 5 phút)    giữ ACCESS SHARE        ✓ đang chạy
10:00:05  ALTER TABLE ... RENAME               cần ACCESS EXCLUSIVE    ⏳ chờ query báo cáo
10:00:06  SELECT đơn hàng của khách            cần ACCESS SHARE        ⏳ xếp hàng SAU câu ALTER
10:00:06  INSERT đơn mới                       cần ROW EXCLUSIVE       ⏳ xếp hàng SAU câu ALTER
   ...    hàng trăm query khác                                         ⏳ ...
10:04:10  Query báo cáo xong → ALTER chạy 3ms → cả hàng đợi chạy tiếp
```

`SELECT` thường vốn không xung đột với `SELECT` báo cáo. Nhưng PostgreSQL xếp khóa theo **hàng đợi**: câu `ALTER` đã đứng chờ trước, nên mọi yêu cầu đến sau, dù chỉ là đọc, đều phải chờ sau nó. Trong 4 phút đó, mỗi request giữ một connection trong lúc chờ, nên pool của mọi pod cạn sạch (bài 63).

### Sự cố 2: rolling deploy = 2 phiên bản code chạy cùng lúc

```
               10:00          10:02          10:04          10:06
Pod 1-2 (v1)   ████ đọc customer_name ██████████████ ✗ cột không còn
Pod 3-4 (v1)   ████████████████████████ ✗                  → thay bằng v2
Pod 5-6 (v2)          [Flyway: RENAME] ████ đọc recipient_name ✓
```

Trong lúc rolling update, code **v1** và **v2** cùng chạy trên **một** database. Schema chỉ có một: cột đã đổi tên thì v1 lỗi, chưa đổi tên thì v2 lỗi. Không có thời điểm nào mà cả hai cùng đúng.

Rollback cũng không cứu được: quay về v1 thì v1 lại không tìm thấy `customer_name`.

Quy tắc rút ra: **mỗi migration phải tương thích với cả phiên bản code đang chạy lẫn phiên bản sắp chạy. Mỗi câu DDL phải có `lock_timeout`, để chờ lâu thì tự bỏ cuộc thay vì chặn cả bảng.**

---

## 3. Cách làm: expand – contract

Thay vì một bước "đổi", ta chia thành nhiều release. Release nào cũng giữ schema tương thích với code của release trước nó.

| Release | Migration | Code | v(N−1) và v(N) cùng chạy được? |
|---|---|---|---|
| 1. **Expand** | `ADD COLUMN recipient_name` (cho phép `NULL`) | Ghi **cả 2** cột, đọc cột cũ | ✓ v0 không biết cột mới, không sao |
| 2. Backfill | Job chép dữ liệu cũ sang cột mới theo batch | Như release 1 | ✓ |
| 3. Chuyển đọc | Thêm `NOT NULL` cho cột mới (cách an toàn ở dưới) | Ghi cả 2, **đọc cột mới** | ✓ cả hai vẫn ghi đủ 2 cột |
| 4. Ngừng ghi cũ | Bỏ `NOT NULL` ở cột cũ (nếu có) | Chỉ ghi và đọc cột mới | ✓ v3 vẫn đọc cột mới |
| 5. **Contract** | `DROP COLUMN customer_name` | Như release 4 | ✓ không ai dùng cột cũ nữa |

Mất 4–5 lần deploy thay vì 1. Nhưng lần deploy nào cũng rollback được về phiên bản liền trước, và không lần nào có downtime.

> Không phải lúc nào cũng cần đủ 5 bước. **Thêm** cột nullable, **thêm** bảng, **thêm** index (`CONCURRENTLY`) vốn đã tương thích ngược, làm 1 bước là xong. Expand–contract dành cho các thay đổi **phá vỡ** tương thích: đổi tên, đổi kiểu, tách hay gộp cột, xóa.

### Mỗi câu DDL: đặt `lock_timeout`, thất bại thì thử lại

```sql
-- V57__add_recipient_name.sql
SET LOCAL lock_timeout = '3s';      -- chờ khóa quá 3s thì bỏ cuộc, không chặn hàng đợi
ALTER TABLE orders ADD COLUMN recipient_name varchar(255);
```

Flyway mặc định chạy mỗi migration của PostgreSQL trong một transaction, nên dùng `SET LOCAL` là đủ. Nếu gặp lúc có query dài đang chạy, migration thất bại với lỗi `canceling statement due to lock timeout` và transaction rollback sạch. Hệ thống chỉ bị chặn tối đa 3 giây, và bạn chạy lại migration vào lúc khác.

Thêm `statement_timeout` cho các query báo cáo, hoặc đưa chúng sang read replica (bài 42), để không còn câu `SELECT` nào giữ khóa trên bảng chính hàng phút.

### Backfill theo batch, không dùng một câu `UPDATE` khổng lồ

```sql
-- ✗ Một transaction sửa 5 triệu dòng: giữ khóa dòng rất lâu, sinh WAL và bảng phình to,
--   replica bị trễ, lỗi giữa chừng là mất trắng
UPDATE orders SET recipient_name = customer_name WHERE recipient_name IS NULL;
```

```java
@Component
@RequiredArgsConstructor
public class RecipientNameBackfill {

    private final JdbcTemplate jdbc;

    public void run() {
        int updated;
        do {
            // ✓ mỗi batch là một transaction ngắn (JdbcTemplate auto-commit từng câu)
            updated = jdbc.update("""
                    UPDATE orders SET recipient_name = customer_name
                    WHERE id IN (
                        SELECT id FROM orders
                        WHERE recipient_name IS NULL AND customer_name IS NOT NULL
                        LIMIT 5000)
                    """);
            sleepQuietly(Duration.ofMillis(200));     // nhường tài nguyên cho traffic thật
        } while (updated > 0);
    }
}
```

PostgreSQL không có `UPDATE ... LIMIT`, nên phải chọn `id` bằng subquery. Job này chạy lại bao nhiêu lần cũng được (idempotent), vì nó chỉ sửa những dòng chưa có giá trị.

### Thêm `NOT NULL` cho cột đã có dữ liệu

```sql
-- ✗ Quét cả bảng để kiểm tra, trong lúc giữ ACCESS EXCLUSIVE
ALTER TABLE orders ALTER COLUMN recipient_name SET NOT NULL;
```

Cách an toàn (từ PostgreSQL 12):

```sql
-- V60: thêm ràng buộc mà KHÔNG kiểm tra dữ liệu cũ, khóa chỉ giữ trong tích tắc
SET LOCAL lock_timeout = '3s';
ALTER TABLE orders ADD CONSTRAINT chk_recipient_name_nn CHECK (recipient_name IS NOT NULL) NOT VALID;

-- V61: kiểm tra dữ liệu cũ, chỉ cần khóa SHARE UPDATE EXCLUSIVE (đọc và ghi vẫn chạy bình thường)
ALTER TABLE orders VALIDATE CONSTRAINT chk_recipient_name_nn;

-- V62: PostgreSQL thấy đã có CHECK hợp lệ nên KHÔNG quét bảng nữa
SET LOCAL lock_timeout = '3s';
ALTER TABLE orders ALTER COLUMN recipient_name SET NOT NULL;
ALTER TABLE orders DROP CONSTRAINT chk_recipient_name_nn;
```

Foreign key cũng làm theo kiểu tương tự: `ADD CONSTRAINT ... FOREIGN KEY ... NOT VALID`, sau đó mới `VALIDATE CONSTRAINT`.

### Bảng tra nhanh với PostgreSQL

| Thay đổi | Mức độ nguy hiểm | Cách làm an toàn |
|---|---|---|
| Thêm cột nullable, hoặc có `DEFAULT` hằng số | Thấp (từ PG 11 chỉ sửa metadata) | `lock_timeout` là đủ |
| Thêm cột có `DEFAULT` là hàm volatile (`clock_timestamp()`, `random()`...) | **Cao**: viết lại cả bảng | Thêm cột nullable, backfill, rồi đặt default |
| Đổi tên cột hoặc bảng | **Phá tương thích** | Expand–contract |
| Đổi kiểu (`int` → `bigint`) | **Cao**: viết lại cả bảng | Thêm cột mới, backfill, chuyển đổi kiểu expand–contract |
| Tăng độ dài `varchar(50)` → `varchar(100)` | Thấp (chỉ sửa metadata) | `lock_timeout` là đủ |
| `SET NOT NULL` | **Cao**: quét bảng trong lúc khóa | `CHECK ... NOT VALID` → `VALIDATE` → `SET NOT NULL` |
| Tạo index | **Cao**: chặn ghi | `CREATE INDEX CONCURRENTLY` (bài 17) |
| Xóa cột | Thấp ở DB, nhưng **phá tương thích** nếu code còn dùng | Bước contract, sau khi không còn code nào dùng cột |

---

## 4. Code sau khi sửa

Kịch bản đổi tên được chia thành các release như bảng ở mục 3. Đây là phần code của **release 1 (expand)**:

```sql
-- V57__add_recipient_name.sql
SET LOCAL lock_timeout = '3s';
ALTER TABLE orders ADD COLUMN recipient_name varchar(255);
```

```java
@Entity
@Table(name = "orders")
public class Order {

    @Column(name = "customer_name")
    private String customerName;          // vẫn đọc từ cột cũ ở release 1–2

    @Column(name = "recipient_name")
    private String recipientName;         // cột mới, ghi song song

    public void changeRecipient(String name) {
        this.customerName = name;         // ✓ ghi cả hai: pod v0 đọc cột cũ vẫn đúng
        this.recipientName = name;
    }

    public String recipient() {
        return customerName;              // release 3 đổi thành recipientName
    }
}
```

Flyway chạy như một bước riêng trước khi rollout, không chạy trong lúc app khởi động:

```yaml
# application.yml của app
spring:
  flyway:
    enabled: false          # migration chạy ở bước "migrate" của pipeline (Kubernetes Job), không phải lúc pod start
```

Như vậy, migration lâu cũng không làm liveness probe giết pod. Migration lỗi thì dừng pipeline trước khi có pod mới nào lên. Và không có 6 pod cùng tranh nhau chạy Flyway.

> Flyway tự nhận ra `CREATE INDEX CONCURRENTLY` trên PostgreSQL và chạy câu đó ngoài transaction. Nên để câu này trong một file migration riêng: trộn chung với câu cần transaction thì Flyway báo lỗi, trừ khi bật `mixed`.

### Kiểm chứng trước khi lên production

1. **Chạy migration trên bản sao dữ liệu cỡ production**, và trong lúc đó chạy thêm một query dài trên `orders`. Phải thấy migration thất bại sau 3 giây (`lock timeout`) thay vì treo cả bảng.
2. **Test tương thích N−1 trong CI:** áp schema mới, rồi chạy bộ integration test của **phiên bản code đang chạy trên production**. Pass thì mới được merge migration.
3. Trong lúc deploy, theo dõi các query đang chờ khóa:

```sql
select pid, wait_event_type, state, now() - query_start as waiting, left(query, 60) as query,
       pg_blocking_pids(pid) as blocked_by
from pg_stat_activity
where wait_event_type = 'Lock';
```

Kết quả sau khi đổi quy trình: lần đổi tên này mất 4 release trong khoảng 2 tuần, không có giây nào downtime. Có 1 lần migration thất bại vì `lock timeout` đúng lúc job báo cáo đang chạy, và lần chạy lại sau đó 10 phút thì thành công.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Bạn thay đổi schema của bảng lớn trên production mà không dừng hệ thống thế nào?"*

> "Em chú ý 2 chuyện. Thứ nhất là khóa. Hầu hết `ALTER TABLE` cần khóa `ACCESS EXCLUSIVE`, và kể cả câu chỉ sửa metadata cũng phải chờ các query đang chạy trên bảng. Trong lúc nó chờ, mọi query đến sau xếp hàng phía sau nó, nên cả bảng bị treo. Vì vậy câu DDL nào em cũng đặt `SET LOCAL lock_timeout`. Những thao tác phải quét hay viết lại bảng thì em làm theo cách không chặn: `CREATE INDEX CONCURRENTLY`, constraint `NOT VALID` rồi mới `VALIDATE`, backfill theo batch nhỏ.
>
> Thứ hai là tương thích. Lúc rolling deploy, code cũ và mới cùng chạy trên một schema, nên mọi migration phải tương thích với cả hai. Với thay đổi phá vỡ tương thích như đổi tên hay đổi kiểu cột, em dùng expand–contract: thêm cột mới, code ghi cả hai cột, backfill, chuyển sang đọc cột mới, ngừng ghi cột cũ, và cuối cùng mới xóa cột cũ. Nhờ vậy lần deploy nào cũng rollback được.
>
> Em từng gặp sự cố một migration `RENAME COLUMN` làm hệ thống treo 4 phút, vì nó chờ sau một query báo cáo, sau đó pod cũ lỗi vì mất cột. Sau vụ đó, team em tách Flyway ra thành bước riêng trong pipeline, bắt buộc có `lock_timeout`, và thêm test chạy code phiên bản trước trên schema mới trong CI."

---

## 6. Câu hỏi đào sâu

**"Thêm cột `NOT NULL DEFAULT 'WEB'` vào bảng 50 triệu dòng có khóa bảng lâu không?"**

> Với PostgreSQL từ bản 11 thì không: default là hằng số nên PostgreSQL chỉ lưu nó vào metadata, các dòng cũ khi đọc lên tự nhận giá trị đó, không viết lại bảng. Chỉ cần `lock_timeout` để không bị kẹt trong hàng đợi khóa. Nhưng nếu default là hàm volatile, như `clock_timestamp()` hay `gen_random_uuid()`, thì mỗi dòng cần một giá trị khác nhau, và PostgreSQL phải viết lại cả bảng trong lúc giữ khóa.
>
> MySQL 8 cũng có `ALGORITHM=INSTANT` cho việc thêm cột, nhưng điều kiện áp dụng khác nhau giữa các bản 8.0.x. Em sẽ ghi rõ `ALGORITHM=INSTANT` để MySQL báo lỗi thay vì âm thầm chuyển sang cách viết lại bảng.

**"Migration chạy hỏng thì rollback thế nào?"**

> Với PostgreSQL, DDL nằm được trong transaction, nên một migration lỗi giữa chừng sẽ rollback sạch, trừ những câu như `CREATE INDEX CONCURRENTLY` (phải dọn index `INVALID` bằng tay). Còn migration đã chạy thành công thì em không "undo", mà **roll forward**: viết một migration mới để sửa. Bản Community của Flyway cũng không có undo.
>
> Expand–contract chính là thứ làm cho rollback an toàn: schema của release N vẫn chạy được với code của release N−1, nên khi code mới có lỗi, em chỉ cần rollback code, không phải đụng tới schema.

**"Sao không để Flyway chạy lúc app khởi động cho tiện?"**

> Với app nhỏ, một instance, thì vẫn ổn. Nhưng nhiều pod thì có mấy vấn đề. Các pod cùng khởi động sẽ tranh khóa trên bảng `flyway_schema_history`: chỉ một pod chạy migration, các pod khác phải chờ. Migration lâu thì pod không qua được probe và bị restart giữa chừng. Migration lỗi thì phát hiện ra khi pod mới đã bắt đầu thay pod cũ. Tách ra thành một bước riêng trước khi rollout thì thứ tự rõ ràng: migration xong và thành công rồi mới deploy code, và chỉ có một nơi chạy migration.

---

## 7. Ghi nhớ nhanh

- `ALTER TABLE` cần **`ACCESS EXCLUSIVE`**. Câu nhanh mà phải chờ query dài thì **mọi query đến sau xếp hàng sau nó**. Luôn đặt `SET LOCAL lock_timeout`.
- Rolling deploy = **code cũ và mới chạy cùng lúc** trên một schema. Mọi migration phải tương thích với cả hai.
- Thay đổi phá vỡ tương thích (đổi tên, đổi kiểu): **expand → ghi cả hai → backfill → đọc mới → ngừng ghi cũ → contract**.
- Bảng lớn: backfill **theo batch**, index `CONCURRENTLY`, `NOT NULL`/FK làm qua `NOT VALID` → `VALIDATE`.
- Chạy migration ở **bước riêng** trước khi deploy, test code phiên bản N−1 trên schema mới, migration hỏng thì **roll forward**.
