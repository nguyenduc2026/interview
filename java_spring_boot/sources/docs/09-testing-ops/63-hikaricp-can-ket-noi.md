---
title: "Tải tăng thì API treo: Connection is not available, request timed out after 30000ms"
number: 63
read_time: 12
frequency: 4
level: Mid–Senior
description: "HikariCP cạn kết nối: vì sao gọi API ngoài trong `@Transactional` làm treo cả những API không liên quan, tính số connection bằng định luật Little, connection leak, `REQUIRES_NEW` tự khóa pool, và chọn pool size thế nào."
tags:
  - spring
  - hikaricp
  - transaction
  - performance
---

# Bài 63: Tải tăng thì API treo: `Connection is not available, request timed out after 30000ms`

> **Phần 9: Testing và vận hành** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, HikariCP 5.x, PostgreSQL, Micrometer
>
> **Sau bài này bạn trả lời được:** Connection pool hoạt động thế nào, vì sao bị cạn? Pool size nên đặt bao nhiêu? Vì sao không nên gọi API ngoài trong transaction?

---

## 1. Bối cảnh

Tối Black Friday, khoảng 21h. Cổng thanh toán của đối tác bắt đầu chậm: bình thường phản hồi trong 300ms, giờ mất 4–6 giây. Năm phút sau, **toàn bộ** API của hệ thống treo: xem sản phẩm, xem giỏ hàng, đăng nhập. Kể cả những API không hề gọi tới cổng thanh toán.

Log tràn ngập:

```
org.springframework.transaction.CannotCreateTransactionException:
  Could not open JPA EntityManager for transaction
Caused by: org.hibernate.exception.JDBCConnectionException: Unable to acquire JDBC Connection
Caused by: java.sql.SQLTransientConnectionException:
  HikariPool-1 - Connection is not available, request timed out after 30000ms
  (total=10, active=10, idle=0, waiting=187)
```

Còn PostgreSQL thì CPU chỉ khoảng 15%, rất nhàn. DB không chậm. Các request chỉ đơn giản là **không lấy được connection**.

Code thanh toán:

```java
@Service
@RequiredArgsConstructor
public class CheckoutService {

    private final OrderRepository orderRepo;
    private final PaymentGatewayClient gateway;

    @Transactional
    public CheckoutResult checkout(CheckoutRequest req) {
        Order order = orderRepo.save(Order.pending(req));                 // lấy connection ở đây

        PaymentResult result = gateway.charge(order.getId(), order.getTotal());   // HTTP 4–6 giây

        order.applyPayment(result);
        return CheckoutResult.from(order);
    }                                                                     // commit, trả connection
}
```

Nhìn qua rất tự nhiên: tạo đơn, thanh toán, cập nhật kết quả, tất cả trong một transaction cho "an toàn".

---

## 2. Vì sao xảy ra: thời gian giữ connection quyết định tất cả

### Connection bị giữ trong suốt transaction

`@Transactional` lấy connection từ pool ngay khi cần chạy câu SQL đầu tiên, và chỉ trả về khi **commit hoặc rollback**. Trong lúc chờ cổng thanh toán, connection không làm gì cả, nhưng không ai khác dùng được nó:

```
checkout()  |─ INSERT ─|────────── chờ cổng thanh toán 5 giây ──────────|─ UPDATE, COMMIT ─|
connection: [================== bị giữ khoảng 5 giây, DB thật ra chỉ làm việc 5ms ==================]
```

### Định luật Little: cần bao nhiêu connection

Số connection bị chiếm cùng lúc ≈ **số request mỗi giây × thời gian giữ connection**:

| Tình huống | Request/giây | Thời gian giữ | Connection cần |
|---|---|---|---|
| Bình thường | 40 | 0,3s (gồm cả gọi cổng 300ms) | **12** |
| Cổng chậm | 40 | 5s | **200** |
| Cổng chậm, tách lời gọi HTTP ra khỏi transaction | 40 | 0,01s | **0,4** |

Pool có 10 connection. Ngày thường thì vừa đủ, thậm chí hơi thiếu nhưng không ai thấy. Cổng chậm thì cần 200: 10 request lấy được connection, 187 request khác xếp hàng chờ. Chờ quá `connectionTimeout` (mặc định **30 giây**) thì ném exception.

### Vì sao cả những API không liên quan cũng chết

Pool là **dùng chung**. API xem sản phẩm chỉ cần connection 2ms, nhưng nó phải xếp hàng cùng 187 request checkout đang chờ. Thêm vào đó, Tomcat có 200 thread: thread nào cũng đang chờ connection thì cũng không còn thread để nhận request mới. Một đối tác chậm đã kéo sập toàn hệ thống. Đây là hiệu ứng dây chuyền (cascading failure).

Quy tắc rút ra: **đừng bao giờ làm việc chậm (gọi HTTP, gửi email, xử lý file) trong lúc đang giữ connection. Pool cạn thường do giữ connection quá lâu, hiếm khi do pool quá nhỏ.**

### Những nguyên nhân khác cũng làm cạn pool

| Nguyên nhân | Dấu hiệu | Bài liên quan |
|---|---|---|
| Gọi API ngoài, sleep, xử lý nặng trong `@Transactional` | `active` = max, DB nhàn | Bài này |
| Open Session in View giữ connection đến cuối request | Connection bị giữ cả lúc serialize JSON, render | Bài 10 |
| Query chậm | `active` cao, DB bận, `pg_stat_activity` có nhiều query chạy lâu | Bài 17 |
| Chờ khóa dòng (flash sale, `FOR UPDATE`) | `wait_event_type = 'Lock'` trong `pg_stat_activity` | Bài 18, 19 |
| **Connection leak**: tự `getConnection()` mà không đóng | `active` tăng dần theo thời gian và không bao giờ giảm | Mục 3 |
| **`REQUIRES_NEW` lồng nhau** | Treo ngay cả khi tải thấp, nếu số request đồng thời ≥ pool size | Mục 3 |

---

## 3. Cách sửa

### Cách A: Đưa lời gọi chậm ra khỏi transaction (sửa tận gốc)

Chia thành 3 bước, chỉ bước 1 và bước 3 cần DB, và mỗi bước là một transaction ngắn:

```java
// Trước: 1 transaction 5 giây
@Transactional
public CheckoutResult checkout(CheckoutRequest req) { save → charge (HTTP) → update }

// Sau: 2 transaction vài ms, lời gọi HTTP nằm giữa, không giữ connection
public CheckoutResult checkout(CheckoutRequest req) {
    Order order = tx.execute(s -> orderRepo.save(Order.pending(req)));        // tx 1: ~5ms

    PaymentResult result = gateway.charge(order.getId(), order.getTotal());   // không giữ connection

    return tx.execute(s -> {                                                  // tx 2: ~5ms
        Order o = orderRepo.findById(order.getId()).orElseThrow();
        o.applyPayment(result);
        return CheckoutResult.from(o);
    });
}
```

Đánh đổi: giữa bước 1 và bước 3 có thể có sự cố (pod chết, timeout), và đơn sẽ kẹt ở trạng thái `PENDING`. Phải có thêm:

- Gửi kèm **idempotency key** (ví dụ chính `orderId`) khi gọi cổng thanh toán, để retry không trừ tiền 2 lần (bài 22).
- Một job định kỳ quét đơn `PENDING` quá 15 phút, hỏi lại trạng thái từ cổng thanh toán rồi cập nhật đơn (bài 40).

Đây là cái giá phải trả. Nó vẫn tốt hơn nhiều so với việc cả hệ thống sập mỗi khi đối tác chậm.

### Cách B: Timeout ở mọi tầng, để thất bại nhanh

```yaml
spring:
  datasource:
    hikari:
      connection-timeout: 3000      # chờ connection tối đa 3s thay vì 30s, lỗi sớm còn hơn treo
  jpa:
    open-in-view: false             # bài 10
```

```java
@Bean
RestClient paymentRestClient(RestClient.Builder builder) {
    var factory = new JdkClientHttpRequestFactory(
            HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build());
    factory.setReadTimeout(Duration.ofSeconds(5));          // không bao giờ chờ đối tác vô hạn
    return builder.requestFactory(factory).baseUrl(paymentBaseUrl).build();
}
```

Với `connection-timeout` 30 giây, mỗi request lỗi giữ thread Tomcat suốt 30 giây, và người dùng nhìn màn hình quay suốt 30 giây. Với 3 giây, request lỗi nhanh, giải phóng thread, và client có thể retry hoặc hiện thông báo.

Có thể thêm `@Transactional(timeout = 5)` để giới hạn thời gian của từng transaction.

### Cách C: Ngăn đối tác chậm kéo cả hệ thống

Kể cả khi đã tách ra khỏi transaction, 200 thread Tomcat vẫn có thể bị chiếm hết để chờ cổng thanh toán. Lúc đó, giới hạn số lời gọi đồng thời tới cổng bằng **bulkhead**, và ngắt mạch khi cổng lỗi liên tục bằng **circuit breaker**. Cả hai đều có trong Resilience4j (bài 25).

### Tìm connection leak

```java
// ✗ Tự lấy connection mà không đóng: mỗi lần gọi "mất" 1 connection vĩnh viễn
Connection conn = dataSource.getConnection();
PreparedStatement ps = conn.prepareStatement(sql);
...

// ✓ try-with-resources, hoặc tốt hơn là dùng JdbcTemplate/JdbcClient
try (Connection conn = dataSource.getConnection();
     PreparedStatement ps = conn.prepareStatement(sql)) { ... }
```

Bật leak detection ở staging:

```yaml
spring.datasource.hikari.leak-detection-threshold: 10000    # connection bị giữ quá 10s thì log stack trace
```

```
WARN  com.zaxxer.hikari.pool.ProxyLeakTask : Connection leak detection triggered for
      org.postgresql.jdbc.PgConnection@3c5ab7 on thread http-nio-8080-exec-7, stack trace follows
java.lang.Exception: Apparent connection leak detected
    at com.shop.report.LegacyReportDao.export(LegacyReportDao.java:42)
```

Stack trace chỉ ra đúng dòng code đã lấy connection mà không trả. Ở production, cảnh báo này cũng bắt được cả những transaction dài như trong bối cảnh: không phải leak thật, nhưng là một dấu hiệu đáng lo.

### Bẫy: `REQUIRES_NEW` tự khóa pool

```java
@Transactional
public void placeOrder(...) {             // giữ connection #1
    ...
    auditService.log(...);                // @Transactional(propagation = REQUIRES_NEW) → cần connection #2
}
```

Mỗi request cần **2 connection cùng lúc**. Pool có 10, 10 request đồng thời đều đã lấy connection #1, và cả 10 cùng chờ connection #2. Không ai trả connection nào, vì mỗi request đang chờ chính connection mà các request khác giữ. Kết quả là treo đúng 30 giây rồi lỗi hàng loạt, ngay cả khi tải không cao. Đây là một kiểu deadlock ở tầng pool.

Cách xử lý: hạn chế `REQUIRES_NEW` trong luồng có tải cao (bài 08). Thay vào đó, ghi audit sau khi commit (`@TransactionalEventListener(phase = AFTER_COMMIT)`), hoặc dùng outbox.

### Chọn pool size thế nào

Phản xạ đầu tiên của mọi người là tăng `maximum-pool-size` lên 100. Thường đó là bước sai:

- PostgreSQL tạo **một process** cho mỗi connection. Nhiều connection đồng thời làm tốn RAM và tăng chi phí chuyển đổi ngữ cảnh, nên **tổng throughput giảm**, không tăng.
- Tổng connection = **số pod × pool size**. 8 pod × 100 = 800, vượt xa `max_connections` mặc định (100). Lúc scale lên là pod mới không kết nối được DB.
- Nếu nguyên nhân là giữ connection 5 giây, thì pool 100 chỉ giúp hệ thống trụ thêm vài phút trước khi lại cạn.

Wiki của HikariCP gợi ý điểm khởi đầu `connections = (số core × 2) + số ổ đĩa`. Đây là số connection **chạy query đồng thời** mà DB xử lý hiệu quả, tính ở phía DB. Với DB 4 core thì khoảng 10. Chạy nhiều pod thì tổng connection của các pod sẽ vượt con số này: giữ pool mỗi pod nhỏ, hoặc đặt PgBouncer phía trước DB, rồi đo và chỉnh dần. Phải giữ được: `số pod × pool size + dư cho migration, công cụ admin < max_connections`.

---

## 4. Code sau khi sửa

```java
@Service
@RequiredArgsConstructor
public class CheckoutService {

    private final OrderRepository orderRepo;
    private final PaymentGatewayClient gateway;          // RestClient có timeout 2s/5s + Resilience4j
    private final TransactionTemplate tx;

    public CheckoutResult checkout(CheckoutRequest req) {
        // Bước 1: tạo đơn PENDING, commit ngay, trả connection
        Order order = tx.execute(s -> orderRepo.save(Order.pending(req)));

        // Bước 2: gọi cổng thanh toán, KHÔNG giữ connection nào. orderId làm idempotency key.
        PaymentResult result;
        try {
            result = gateway.charge(order.getId(), order.getTotal());
        } catch (GatewayTimeoutException e) {
            return CheckoutResult.pending(order.getId());   // job đối soát sẽ cập nhật sau
        }

        // Bước 3: cập nhật kết quả, transaction ngắn
        return tx.execute(s -> {
            Order o = orderRepo.findById(order.getId()).orElseThrow();
            o.applyPayment(result);
            return CheckoutResult.from(o);
        });
    }
}
```

```yaml
spring:
  jpa:
    open-in-view: false
  datasource:
    hikari:
      maximum-pool-size: 10
      connection-timeout: 3000
      leak-detection-threshold: 20000    # production: chỉ để phát hiện transaction dài bất thường
```

### Kiểm chứng: đo bằng metric và load test

Spring Boot Actuator + Micrometer tự xuất metric của HikariCP. Ba metric quan trọng nhất cần có trên dashboard và cảnh báo:

| Metric | Ý nghĩa | Cảnh báo khi |
|---|---|---|
| `hikaricp.connections.active` | Đang bị dùng | Bằng max trong nhiều phút |
| `hikaricp.connections.pending` | Đang chờ lấy connection | > 0 kéo dài |
| `hikaricp.connections.usage` | Thời gian giữ một connection (timer) | p99 vượt quá vài trăm ms |

Load test bằng k6 với 40 request/giây vào checkout, và giả lập cổng thanh toán chậm 5 giây bằng WireMock:

| | Code cũ | Code mới |
|---|---|---|
| `hikaricp.connections.active` | 10/10 suốt bài test | khoảng 1–2 |
| `hikaricp.connections.pending` | khoảng 180 | 0 |
| p99 của `hikaricp.connections.usage` | khoảng 5,1 giây | khoảng 15ms |
| API xem sản phẩm (chạy song song) | Timeout | p95 khoảng 25ms, không bị ảnh hưởng |
| API checkout | Lỗi sau 30 giây | Chậm khoảng 5 giây (do đối tác), không lỗi |

Dòng cuối là điểm chính: đối tác chậm thì **chỉ** checkout chậm theo, phần còn lại của hệ thống vẫn chạy bình thường.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Gặp lỗi `Connection is not available, request timed out after 30000ms` thì bạn xử lý thế nào?"*

> "Lỗi này có nghĩa là mọi connection trong pool đều đang bị giữ, và request phải chờ quá `connectionTimeout`. Em xem metric `active`, `pending` của HikariCP và CPU của DB. Nếu pool đầy mà DB nhàn, thì vấn đề là connection bị **giữ quá lâu** chứ không phải DB chậm. Số connection cần dùng xấp xỉ bằng số request mỗi giây nhân với thời gian giữ connection, nên giữ 5 giây thay vì 10ms là cần nhiều hơn 500 lần.
>
> Các nguyên nhân em kiểm tra: gọi API ngoài trong `@Transactional`, Open Session in View, query chậm, chờ khóa dòng, connection leak (bật `leakDetectionThreshold` để có stack trace), và `REQUIRES_NEW` khiến mỗi request cần 2 connection.
>
> Cách sửa là đưa việc chậm ra khỏi transaction, giảm `connectionTimeout` để lỗi nhanh, đặt timeout cho HTTP client, và dùng bulkhead với circuit breaker cho đối tác. Em không tăng pool size một cách mù quáng: với PostgreSQL mỗi connection là một process, và tổng connection của mọi pod phải nằm dưới `max_connections`.
>
> Em từng gặp đúng sự cố này hôm Black Friday: cổng thanh toán chậm 5 giây làm sập cả hệ thống, vì checkout gọi cổng trong transaction. Em tách thành 2 transaction ngắn, lời gọi HTTP nằm giữa, dùng `orderId` làm idempotency key, và thêm job đối soát đơn `PENDING`. Load test lại cùng kịch bản thì chỉ checkout chậm, các API khác không bị ảnh hưởng."

---

## 6. Câu hỏi đào sâu

**"`maxLifetime`, `idleTimeout`, `keepaliveTime` của HikariCP dùng để làm gì?"**

> `maxLifetime` (mặc định 30 phút) là tuổi tối đa của một connection: hết hạn thì Hikari đóng và tạo connection mới. Nó phải **ngắn hơn** thời gian mà DB, firewall hay load balancer tự cắt connection im lặng. Nếu không, Hikari sẽ đưa ra một connection đã chết, và log có dạng `Failed to validate connection ... Possibly consider using a shorter maxLifetime value`.
>
> `idleTimeout` chỉ có tác dụng khi `minimumIdle` nhỏ hơn `maximumPoolSize`: connection rảnh quá lâu sẽ bị đóng bớt. Hikari khuyên để pool cố định, tức `minimumIdle = maximumPoolSize`. `keepaliveTime` định kỳ "chạm" vào connection đang rảnh để mạng không coi nó là chết.

**"Bật Virtual Threads thì có còn cạn pool không?"**

> Còn, và có khi dễ cạn hơn. Virtual threads cho phép phục vụ hàng nghìn request đồng thời thay vì 200, nhưng pool vẫn chỉ có 10 connection. Trước đây, giới hạn 200 thread của Tomcat vô tình chặn bớt tải trước khi tới pool. Giờ hàng nghìn virtual thread cùng xếp hàng chờ connection. Pool trở thành điểm điều tiết chính, nên `connectionTimeout` ngắn và metric `pending` càng quan trọng.
>
> Trên Java 21 còn một chi tiết nữa: virtual thread bị "ghim" (pinned) vào thread thật khi chờ bên trong khối `synchronized`, mà một số driver JDBC dùng `synchronized` khá nhiều. JDK 24 đã xử lý phần lớn vấn đề này (JEP 491). Với Java 21, nên dùng bản driver mới, và theo dõi bằng `-Djdk.tracePinnedThreads`.

**"Tách transaction ra thì mất tính nguyên tử. Nếu pod chết sau khi trừ tiền nhưng trước khi cập nhật đơn thì sao?"**

> Đúng là không còn "tất cả hoặc không gì cả" trong một transaction DB. Nhưng thực ra trước đó cũng không có: cổng thanh toán là hệ thống ngoài, không nằm trong transaction của mình. Kể cả khi gọi cổng bên trong `@Transactional`, nếu cổng trừ tiền xong mà mình commit lỗi thì tiền vẫn bị trừ.
>
> Cách đúng là thiết kế cho chuyện này: đơn có trạng thái `PENDING` rõ ràng, gọi cổng với idempotency key để retry an toàn, nhận webhook từ cổng, và có job đối soát quét đơn `PENDING` lâu rồi hỏi lại cổng. Đây là bài toán transaction xuyên hệ thống ở bài 34, cổng thanh toán chỉ là một "service" khác.

---

## 7. Ghi nhớ nhanh

- Connection cần ≈ **request/giây × thời gian giữ connection**. Pool cạn thường do **giữ lâu**, hiếm khi do pool nhỏ.
- **Không gọi HTTP, gửi email hay xử lý file trong `@Transactional`.** Tách thành nhiều transaction ngắn, kèm idempotency key và job đối soát.
- Nguyên nhân khác: OSIV, query chậm, chờ khóa, **connection leak** (`leakDetectionThreshold`), **`REQUIRES_NEW`** cần 2 connection mỗi request.
- Timeout ở mọi tầng: `connection-timeout` ngắn (vài giây), read timeout cho HTTP client, bulkhead và circuit breaker cho đối tác.
- Pool size: bắt đầu nhỏ (khoảng 10), **số pod × pool < `max_connections`**. Theo dõi `hikaricp.connections.active/pending/usage`.
