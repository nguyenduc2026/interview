# Ôn phỏng vấn Backend Java Spring Boot qua bài toán thực tế

> Series blog cho dev Backend khoảng 3 năm kinh nghiệm, chuẩn bị phỏng vấn lên Mid/Senior.
> Mỗi bài bắt đầu từ **một lỗi hoặc bài toán có thật**, không phải từ định nghĩa.
>
> Stack dùng trong code mẫu: **Java 21, Spring Boot 3.x, Spring Data JPA (Hibernate 6), PostgreSQL**.

---

## 1. Cách viết mỗi bài

Bài nào cũng đi theo đúng 6 bước sau:

| # | Phần | Nội dung |
|---|------|----------|
| 1 | **Bối cảnh** | Chuyện xảy ra ở dự án: "API danh sách đơn hàng mất 4 giây…" |
| 2 | **Vì sao xảy ra** | Giải thích cơ chế bên dưới, chỉ vừa đủ để hiểu lỗi |
| 3 | **Cách sửa** | Code **trước / sau**, chạy được, có số liệu so sánh |
| 4 | **Trả lời phỏng vấn** | Câu hỏi interviewer sẽ đặt và cách trả lời trong 1–2 phút |
| 5 | **Câu hỏi đào sâu** | 2–3 câu interviewer hay hỏi tiếp, kèm gợi ý trả lời |
| 6 | **Ghi nhớ nhanh** | 3–5 gạch đầu dòng để đọc lại trước buổi phỏng vấn |

Mỗi bài dài khoảng 5–10 phút đọc.

---

## 2. Danh sách bài

### Phần 1: Java Core qua các bug thực tế

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| 01 | Bỏ object vào HashMap rồi `get()` lại ra `null` | `equals`/`hashCode`, HashMap hoạt động thế nào, key mutable |
| 02 | Đếm lượt xem bị thiếu khi nhiều người truy cập cùng lúc | Race condition, `synchronized`, `AtomicInteger`, `ConcurrentHashMap` |
| 03 | Xóa phần tử trong vòng `for` thì văng `ConcurrentModificationException` | Iterator, fail-fast, `removeIf` |
| 04 | App chạy 3 ngày thì chết vì `OutOfMemoryError` | Heap/Stack, GC, memory leak, đọc heap dump |
| 05 | Gọi 3 API bên ngoài tuần tự mất 3 giây | `CompletableFuture`, thread pool, Virtual Threads (Java 21) |
| 06 | `NullPointerException` ở production và cách dùng `Optional` cho đúng | Optional: dùng đúng và dùng sai |
| 07 | Viết Java hiện đại: refactor code cũ bằng Stream, `record`, sealed class, switch pattern matching, và khi nào **không nên** dùng Stream | Stream API, các tính năng Java 17–21, hiệu năng, độ dễ đọc |

### Phần 2: Spring Boot, những lỗi ai cũng từng gặp

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| ✅ 08 | [Có `@Transactional` mà lỗi vẫn không rollback](sources/docs/02-spring-boot/08-transactional-khong-rollback.md) | Proxy, self-invocation, checked exception, propagation |
| ✅ 09 | [Trang danh sách đơn hàng chạy 301 câu query](sources/docs/02-spring-boot/09-danh-sach-don-hang-301-query.md) | Hibernate N+1, `JOIN FETCH`, `@EntityGraph`, batch size |
| 10 | `LazyInitializationException` khi trả entity ra API | Lazy loading, Open Session in View, DTO projection |
| 11 | User A nhìn thấy dữ liệu của user B | Bean singleton giữ state, bean scope, thread-safety |
| 12 | App không khởi động được vì circular dependency | Constructor injection, IoC/DI, cách tách service |
| 13 | Làm đăng nhập JWT + refresh token từ đầu | Spring Security filter chain, stateless auth |
| 14 | Log mọi request mà không sửa từng controller | Filter, Interceptor, AOP: khác nhau thế nào, khi nào dùng cái nào |
| 15 | Mỗi API trả lỗi một kiểu, frontend phải xử lý riêng từng chỗ | `@RestControllerAdvice`, chuẩn hóa format lỗi |
| 16 | Spring Boot "tự biết" cấu hình DataSource bằng cách nào? | Auto-configuration, `@Conditional`, tự viết một starter nhỏ |

### Phần 3: Database, chỗ dễ ghi điểm nhất

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| 17 | Query mất 8 giây trên bảng 5 triệu dòng | Index B-Tree, `EXPLAIN`, composite index, quy tắc leftmost prefix |
| 18 | Flash sale bán vượt số hàng tồn kho | Isolation level, optimistic lock (`@Version`), `SELECT … FOR UPDATE` |
| 19 | Log báo deadlock lúc 2 giờ sáng | Deadlock xảy ra thế nào, cách đọc log, cách tránh |
| 20 | Mở trang 10.000 của danh sách thì rất chậm | Offset pagination vs keyset/cursor pagination |
| 21 | Thêm cột vào bảng lớn mà không phải dừng hệ thống | Flyway/Liquibase, chiến lược expand-contract |
| 50 | Viết SQL trực tiếp: top 3 sản phẩm bán chạy mỗi tháng | `GROUP BY`/`HAVING`, CTE, window function (`ROW_NUMBER`, `RANK`, `DENSE_RANK`) |
| 51 | Viết SQL trực tiếp: tìm dữ liệu trùng, khách hàng chưa từng mua hàng | Các loại JOIN, `NOT EXISTS` vs `NOT IN` (bẫy `NULL`), self join |

### Phần 4: Thiết kế API

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| 22 | User bấm "Thanh toán" 2 lần và bị trừ tiền 2 lần | Idempotency key, chống request trùng |
| 23 | Thiết kế REST API cho module đơn hàng | Đặt tên resource, status code, versioning, phân trang |
| 24 | Đối tác gọi API dồn dập làm sập server | Rate limiting: token bucket, Redis, Bucket4j |
| 25 | Một service bên ngoài bị treo kéo sập cả hệ thống | Timeout, retry, circuit breaker (Resilience4j) |

### Phần 5: System design cho Mid-level

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| 26 | Traffic tăng gấp 10 lần thì trang chủ chậm | Cache Redis, cache-aside, invalidation, cache stampede |
| 27 | API đăng ký chậm vì phải chờ gửi email | Message queue, xử lý async, so sánh Kafka và RabbitMQ, khi nào chọn cái nào |
| 28 | Thiết kế URL shortener, làm như một buổi phỏng vấn thật | Ước lượng tải, sinh ID, chọn database, cache, scale |
| 29 | Thiết kế hệ thống gửi thông báo (email, push, SMS) | Queue, retry, xử lý trùng, ưu tiên |
| 30 | Có nên tách microservices không? | Trade-off giữa monolith và microservices, khi nào **chưa** nên tách |

### Phần 6: Vòng nói chuyện và deal lương

| # | Bài toán | Nội dung |
|---|----------|----------|
| 31 | "Giới thiệu dự án gần nhất của bạn" | Kể theo STAR, chọn chi tiết kỹ thuật nào để nói |
| 32 | "Bug khó nhất bạn từng xử lý là gì?" | Chuẩn bị sẵn 3 câu chuyện, dùng lại được cho nhiều câu hỏi |
| 33 | Deal lương và câu hỏi nên hỏi lại nhà tuyển dụng | Cách đưa ra con số, đọc tín hiệu từ công ty |

### Phần 7: Bài toán thực tế ở dự án (kinh nghiệm xử lý)

Phần này để trả lời câu *"Kể một vấn đề khó bạn từng giải quyết"*. Mỗi bài là một tình huống hay gặp, có so sánh nhiều cách làm và lý do chọn cách nào.

| # | Bài toán | Kiến thức / giải pháp |
|---|----------|------------------------|
| ✅ 34 | [Transaction xuyên 2 service: Order tạo đơn, Payment trừ tiền, một bên lỗi thì xử lý sao?](sources/docs/07-real-world/34-transaction-giua-2-service.md) | Vì sao không dùng 2PC, Saga (choreography vs orchestration), bù trừ (compensation), Outbox pattern |
| ✅ 35 | [Export Excel 1 triệu dòng mà server không chết vì OOM](sources/docs/07-real-world/35-export-excel-1-trieu-dong.md) | Đọc stream từ DB (`fetchSize`, `Stream<T>`), `SXSSFWorkbook`, CSV vs Excel, job async + link tải về |
| ✅ 36 | [Import file 1 triệu dòng: nhanh, đúng, báo được dòng lỗi](sources/docs/07-real-world/36-import-1-trieu-dong.md) | JDBC batch insert, vì sao `IDENTITY` làm hỏng batching, `COPY` của PostgreSQL, xử lý theo chunk, Spring Batch, file báo lỗi |
| 37 | Deploy 3 instance thì job `@Scheduled` chạy 3 lần | ShedLock, distributed lock bằng Redis/DB, job idempotent |
| 38 | Message Kafka bị xử lý trùng hoặc sai thứ tự | At-least-once, idempotent consumer, partition key, dead letter topic |
| 39 | Gọi webhook đối tác thất bại liên tục | Retry với exponential backoff + jitter, bảng retry, DLQ, giám sát |
| 40 | Dữ liệu giữa 2 service bị lệch nhau | Eventual consistency, job đối soát (reconciliation), sửa dữ liệu an toàn |
| 41 | Cập nhật DB xong nhưng cache vẫn trả dữ liệu cũ | Cache invalidation, thứ tự update DB/xóa cache, delayed double delete, TTL |
| 42 | Trang báo cáo/dashboard chạy chậm, kéo chậm cả DB chính | Read replica, bảng tổng hợp sẵn, materialized view, chạy lúc thấp điểm |
| 43 | Tìm kiếm `LIKE '%abc%'` chậm trên bảng lớn | Full-text search của PostgreSQL, `pg_trgm`, khi nào cần Elasticsearch |
| 44 | Upload file vài GB qua API | Presigned URL (S3/MinIO), multipart upload, không cho file đi qua server |
| 45 | Gửi 100.000 email marketing mà không bị chặn | Queue, throttling, chia batch, theo dõi bounce |
| 46 | Đơn hàng đặt lúc 23h bị tính sang ngày hôm sau | Timezone, `Instant` vs `LocalDateTime`, lưu UTC, hiển thị theo giờ địa phương |
| 47 | Tổng tiền lệch vài đồng so với hóa đơn | `BigDecimal`, cách làm tròn, thứ tự tính thuế và giảm giá |
| 48 | Chuyển dữ liệu sang hệ thống mới khi hệ thống cũ vẫn đang chạy | Dual write, backfill, kiểm tra dữ liệu, cắt chuyển và rollback |
| 49 | Production chậm bất thường mà local không tái hiện được | Thread dump, heap dump, slow query log, APM/tracing, cách khoanh vùng nguyên nhân |

### Phần 8: Thiết kế code và bảo mật

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| 52 | `if-else` 500 dòng tính phí ship cho 5 hãng vận chuyển | Strategy pattern, Open/Closed, inject `List`/`Map` các strategy trong Spring |
| 53 | Interface hay abstract class? Kế thừa hay composition? | OOP qua ví dụ thật, sealed interface (Java 21), khi nào kế thừa gây hại |
| 54 | Service 3.000 dòng mà không ai dám sửa | SOLID (SRP, DIP), cách tách service an toàn, layered vs hexagonal |
| 55 | Design pattern có sẵn ngay trong Spring | Factory, Builder, Template Method (`JdbcTemplate`), Proxy, Observer (`ApplicationEvent`) |
| 56 | Báo cáo pentest chỉ ra SQL injection, XSS, CSRF | Cách mỗi lỗi xảy ra trong code Spring, cách sửa, OWASP Top 10 |
| 57 | User A xem được đơn của user B chỉ bằng cách đổi ID trên URL | IDOR, phân quyền theo dữ liệu, `@PreAuthorize`, kiểm tra quyền sở hữu |
| 58 | Mật khẩu, API key, secret bị lộ qua log hoặc Git | BCrypt/Argon2, che dữ liệu nhạy cảm khi log, quản lý secret (biến môi trường, Vault), đổi key |

### Phần 9: Testing và vận hành

| # | Bài toán | Kiến thức sẽ bị hỏi |
|---|----------|---------------------|
| 59 | "Bạn viết test thế nào?" | Unit test vs integration test, Mockito, khi nào nên và không nên mock, test pyramid |
| 60 | Test pass ở local nhưng fail trên CI, test dùng H2 chạy khác PostgreSQL | Testcontainers, test flaky, dữ liệu test độc lập |
| 61 | Docker image 800MB, app khởi động rất chậm | Multi-stage Dockerfile, layered jar, cấu hình JVM trong container |
| 62 | Mỗi lần deploy là rớt vài request | Graceful shutdown, readiness/liveness probe, rolling update |
| 63 | Tải tăng thì API treo: `Connection is not available, request timed out after 30000ms` | HikariCP pool cạn kết nối, transaction dài, gọi API ngoài trong transaction, chọn pool size |
| 64 | Có lỗi ở production nhưng không biết request nào gây ra | Structured logging, correlation ID (MDC), Micrometer Tracing |

> Các series riêng, viết sau khi xong series này:
> - **Laravel** và **React**: mỗi series khoảng 8–10 bài, cùng format.
> - **DSA** (`interview/dsa/`): khoảng 15 pattern hay gặp (two pointers, sliding window, hashmap, BFS/DFS…). Mỗi pattern có 1–2 bài LeetCode kèm lời giải Java. Format riêng vì đây là giải bài, không phải kể sự cố.

---

## 3. Bài mẫu rút gọn để xem trước văn phong

### Bài 09: Trang danh sách đơn hàng chạy 301 câu query

**Bối cảnh**

Trang "Đơn hàng của tôi" hiển thị 100 đơn, mỗi đơn kèm tên khách hàng. Ở local chạy nhanh. Lên staging với dữ liệu thật thì API mất 3–4 giây. Bật log SQL lên thì thấy:

```sql
select * from orders limit 100;              -- 1 query
select * from customers where id = ?;        -- lặp lại 100 lần
select * from order_items where order_id = ?; -- lặp lại 100 lần
```

Tổng cộng 1 + 100 + 100 = **201 query** cho một lần gọi API. Nếu có thêm một quan hệ nữa thì lên 301.

**Vì sao xảy ra**

```java
@Entity
public class Order {
    @ManyToOne(fetch = FetchType.LAZY)
    private Customer customer;

    @OneToMany(mappedBy = "order")
    private List<OrderItem> items;
}
```

`LAZY` có nghĩa là Hibernate chưa load `customer` ngay, chỉ load khi code gọi `order.getCustomer()`. Lúc map sang DTO, ta lặp qua 100 đơn và gọi getter, nên mỗi đơn sinh thêm 1 query. Đó chính là **N+1**.

**Cách sửa**

```java
// Trước
List<Order> findByUserId(Long userId);

// Sau: lấy hết bằng 1 query JOIN
@Query("""
    select distinct o from Order o
    join fetch o.customer
    left join fetch o.items
    where o.user.id = :userId
""")
List<Order> findWithDetailsByUserId(Long userId);
```

Kết quả: từ 201 query xuống còn **1 query**, thời gian phản hồi từ khoảng 3,5 giây xuống khoảng 120ms.

> Cẩn thận: `JOIN FETCH` một collection mà kết hợp với phân trang thì Hibernate sẽ phân trang **trên RAM** (log có cảnh báo `HHH90003004`). Gặp trường hợp này thì dùng `@BatchSize` hoặc query 2 bước: lấy ID trước, rồi fetch chi tiết.

**Trả lời phỏng vấn**

> "N+1 là khi lấy N bản ghi bằng 1 query, rồi mỗi bản ghi lại sinh thêm 1 query để load quan hệ lazy. Em phát hiện bằng cách bật log SQL hoặc dùng Hibernate statistics. Cách xử lý tùy trường hợp: `JOIN FETCH` hoặc `@EntityGraph` nếu không phân trang, `@BatchSize` hoặc query 2 bước nếu có phân trang, và projection thẳng ra DTO nếu chỉ cần đọc dữ liệu."

**Câu hỏi đào sâu**

- *"Sao không để mọi quan hệ là `EAGER` cho xong?"* → EAGER áp dụng ở mọi chỗ dùng entity đó, kể cả chỗ không cần, và vẫn có thể sinh N+1 khi query bằng JPQL.
- *"Fetch 2 collection cùng lúc thì sao?"* → Sẽ gặp `MultipleBagFetchException`. Cách xử lý: đổi sang `Set`, hoặc chia thành nhiều query.

**Ghi nhớ nhanh**

- N+1 = 1 query lấy danh sách + N query load quan hệ lazy
- Cách phát hiện: log SQL, Hibernate statistics
- Không phân trang: `JOIN FETCH` / `@EntityGraph`
- Có phân trang: `@BatchSize` hoặc query 2 bước
- Chỉ đọc dữ liệu: projection ra DTO

---

## 4. Lịch ôn đề xuất (6 tuần, khoảng 1 giờ mỗi ngày)

| Tuần | Đọc | Thực hành |
|------|-----|-----------|
| 1 | Phần 1 (Java Core) + Phần 3 (Database, gồm cả viết SQL) | Tự chạy lại code mẫu, tự viết lại các câu SQL mà không xem đáp án |
| 2 | Phần 2 (Spring Boot) + Phần 8 (Thiết kế code, bảo mật) | Áp dụng 2–3 cách sửa vào chính dự án đang làm |
| 3 | Phần 4 (API) + Phần 5 (System design) | Vẽ lại thiết kế của bài 28 mà không xem đáp án |
| 4 | Phần 7 (bài toán thực tế) | Mỗi bài chọn ra 1 tình huống giống dự án của mình, viết thành câu chuyện STAR |
| 5 | Phần 9 (Testing, vận hành) | Viết Testcontainers test và Dockerfile cho dự án của mình |
| 6 | Phần 6 + đọc lại toàn bộ mục "Ghi nhớ nhanh" | Mock interview: Claude hỏi, bạn trả lời, Claude chấm |

---

## 5. Cấu trúc thư mục

```
interview/
└── java_spring_boot/
    ├── overview.md                 ← file này
    ├── plan.md                     ← thứ tự viết và trạng thái review
    └── sources/                    ← trang blog (MkDocs Material)
        ├── mkdocs.yml              ← cấu hình, bảng tên các phần
        ├── requirements.txt
        ├── hooks/forum.py          ← giao diện kiểu diễn đàn, feed trang chủ, số bài trong menu
        └── docs/                   ← BÀI VIẾT nằm ở đây
            ├── index.md            ← trang chủ (feed tự sinh)
            ├── tags.md
            ├── assets/             ← CSS, JS
            ├── 01-java-core/
            │   ├── 01-hashmap-get-ra-null.md
            │   └── ...
            ├── 02-spring-boot/
            ├── ...
            └── 09-testing-ops/
```

Xem trên máy: `cd sources` → `.venv\Scripts\mkdocs serve` → mở http://127.0.0.1:8000. Đẩy lên nhánh `main` thì GitHub Actions tự deploy.

---

## Cần bạn chốt trước khi viết

- [ ] Danh sách bài: thêm, bớt hay đổi thứ tự bài nào?
- [ ] Độ dài bài mẫu ở trên đã vừa chưa, hay cần ngắn hơn / chi tiết hơn?
- [x] Code mẫu dùng **Java 21 + Spring Boot 3** (đã chốt)
- [ ] Có cần thêm bản tiếng Anh cho phần "Trả lời phỏng vấn" không?
