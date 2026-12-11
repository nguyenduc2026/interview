---
title: "PR tự viết tay 4 design pattern mà Spring đã có sẵn"
number: 55
read_time: 12
frequency: 4
level: Mid
description: "Singleton `getInstance()`, JDBC `try/finally`, danh sách listener tự quản, đo thời gian chép vào từng method: chạy được nhưng có 2 bug. Spring đã có sẵn Factory, Template Method, Proxy, Observer, Builder, và cách dùng chúng cho đúng."
tags:
  - spring
  - design-pattern
  - aop
---

# Bài 55: PR tự viết tay 4 design pattern mà Spring đã có sẵn

> **Phần 8: Thiết kế code và bảo mật** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring JDBC, Spring AOP, PostgreSQL
>
> **Sau bài này bạn trả lời được:** Spring dùng những design pattern nào, ở đâu? Singleton của Spring khác Singleton "sách vở" ra sao? `@EventListener` và `@TransactionalEventListener` khác nhau thế nào?

---

## 1. Bối cảnh

Team nhận module voucher do một bạn mới chuyển từ dự án Java thuần sang viết. PR khoảng 1.800 dòng, test pass, chạy trên staging không thấy lỗi. Lúc review có 4 đoạn làm reviewer dừng lại.

**Đoạn 1: Singleton tự viết**

```java
public class PartnerApiClient {

    private static PartnerApiClient instance;
    private final HttpClient http = HttpClient.newHttpClient();
    private final String baseUrl = System.getenv("PARTNER_URL");

    private PartnerApiClient() {}

    public static synchronized PartnerApiClient getInstance() {
        if (instance == null) instance = new PartnerApiClient();
        return instance;
    }
}
```

**Đoạn 2: JDBC viết tay cho báo cáo voucher**

```java
@Transactional
public VoucherReport report(LocalDate from) {
    voucherRepo.markReportGenerated(from);                 // ghi qua JPA, trong transaction
    Connection conn = null; PreparedStatement ps = null; ResultSet rs = null;
    try {
        conn = dataSource.getConnection();                 // ✗ lấy thêm một connection MỚI từ pool
        ps = conn.prepareStatement("SELECT code, COUNT(*) FROM voucher_redemption WHERE ...");
        ...
    } catch (SQLException e) {
        throw new RuntimeException(e);
    } finally {
        closeQuietly(rs); closeQuietly(ps); closeQuietly(conn);
    }
}
```

**Đoạn 3: Observer tự quản lý danh sách listener**

```java
@Service
public class VoucherService {

    private final List<VoucherListener> listeners = new ArrayList<>();

    public void register(VoucherListener l) { listeners.add(l); }   // mỗi listener tự gọi trong @PostConstruct

    @Transactional
    public void redeem(String code, Long userId) {
        Voucher v = voucherRepo.findByCodeForUpdate(code).orElseThrow();
        v.redeem(userId);
        listeners.forEach(l -> l.onRedeemed(v, userId));            // email, cộng điểm, analytics
        orderService.applyDiscount(userId, v);                      // có thể ném exception → rollback
    }
}
```

**Đoạn 4: Đo thời gian chép vào 12 method**

```java
public void redeem(String code, Long userId) {
    long start = System.currentTimeMillis();
    try {
        ...
    } finally {
        log.info("redeem took {} ms", System.currentTimeMillis() - start);
    }
}
```

Code chạy được. Nhưng khi soi kỹ thì có 2 bug đang chờ lên production:

- **Đoạn 2**: `dataSource.getConnection()` **không tham gia** transaction hiện tại. Query báo cáo chạy trên một connection khác, nên không thấy dòng vừa ghi qua JPA (chưa commit), và mỗi request giữ **2 connection** cùng lúc. Tải cao là cạn pool, đúng kịch bản bài 63.
- **Đoạn 3**: listener gửi email chạy **ngay giữa** transaction. Nếu `applyDiscount()` ném exception thì transaction rollback, voucher chưa được dùng, nhưng khách **đã nhận email** "Bạn đã dùng voucher thành công".

Hai đoạn còn lại không gây bug ngay, nhưng: `PartnerApiClient` không mock được trong test và đọc config ngoài cơ chế profile của Spring. Còn 12 đoạn đo thời gian thì sẽ lệch nhau sau vài lần sửa.

---

## 2. Vì sao xảy ra: Spring container chính là một bộ design pattern

Bạn dev kia biết pattern, chỉ là không biết Spring đã làm sẵn những pattern đó. Đi theo một request qua ứng dụng Spring là gặp gần đủ:

```
HTTP request
    │
    ▼
Filter chain (Spring Security, ...)         ← Chain of Responsibility
    │
DispatcherServlet                           ← Front Controller
    │   gọi controller qua HandlerAdapter   ← Adapter
    ▼
VoucherController
    │
    ▼
[Proxy của VoucherService]                  ← Proxy: @Transactional, @Cacheable, @Async
    │
VoucherService (bean singleton)             ← Singleton + Factory: BeanFactory tạo và giữ
    │   jdbcTemplate.query(sql, mapper)     ← Template Method (dạng callback)
    │   events.publishEvent(...)            ← Observer
    ▼
RestClient.builder()...build()              ← Builder
```

Bản có sẵn của Spring đã xử lý những thứ mà bản tự viết hay quên: transaction, thread-safety, vòng đời bean, khả năng thay thế khi test.

Quy tắc rút ra: **trước khi tự viết một pattern, tìm xem Spring đã có điểm mở rộng nào cho việc đó. Tự viết song song với container là tự đi ra ngoài các cơ chế mà container đảm bảo, như transaction hay vòng đời bean.**

---

## 3. Từng pattern: Spring có sẵn gì, dùng thế nào

### Singleton: để container quản lý, đừng tự viết `getInstance()`

Singleton của Spring **khác** Singleton theo nghĩa GoF:

| | Singleton GoF (`getInstance()`) | Bean singleton của Spring |
|---|---|---|
| Phạm vi | Một instance trong cả classloader | Một instance cho mỗi bean definition, trong một container |
| Cách đảm bảo | Constructor `private` | Container chỉ tạo một lần, constructor vẫn `public` |
| Hai instance cùng class | Không được | Được: hai `@Bean` cùng kiểu, phân biệt bằng tên hoặc `@Qualifier` |
| Thay bằng bản giả khi test | Rất khó (static) | Dễ: truyền mock qua constructor hoặc `@MockitoBean` |

```java
// Sau: bean bình thường, config đi qua @ConfigurationProperties
@ConfigurationProperties(prefix = "partner")
public record PartnerProperties(URI baseUrl, Duration connectTimeout, Duration readTimeout) {}

@Component
@RequiredArgsConstructor
public class PartnerApiClient {
    private final RestClient partnerRestClient;   // bean tạo ở @Configuration, xem phần Factory
    ...
}
```

Nhớ đăng ký `PartnerProperties` bằng `@EnableConfigurationProperties(PartnerProperties.class)` hoặc `@ConfigurationPropertiesScan`.

Một điều không đổi: bean singleton dùng chung cho mọi request, nên **không được giữ state theo request** trong field (bài 11).

### Factory: `@Bean` method, `ObjectProvider`, và `Map` các strategy

Cả container của Spring là một factory lớn (`BeanFactory`). Trong code của mình, có 3 chỗ hay dùng:

```java
@Configuration
@EnableConfigurationProperties(PartnerProperties.class)
class PartnerConfig {

    @Bean                                                      // ✓ factory method: tạo object đã cấu hình sẵn
    RestClient partnerRestClient(RestClient.Builder builder, PartnerProperties props) {
        var factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout((int) props.connectTimeout().toMillis());
        factory.setReadTimeout((int) props.readTimeout().toMillis());
        return builder.baseUrl(props.baseUrl().toString()).requestFactory(factory).build();
    }
}
```

- **`@Bean` method** là factory method: nơi duy nhất biết cách tạo một object phức tạp. Ở đây nó còn đặt timeout, thứ mà `HttpClient.newHttpClient()` trong bản cũ không có.
- **`ObjectProvider<T>`**: lấy bean lúc cần thay vì lúc khởi tạo. Dùng khi bean là optional, hoặc là prototype (mục 6).
- Chọn implementation theo điều kiện lúc runtime thì dùng `Map` các strategy như bài 52, không cần viết class `XxxFactory` có `switch` bên trong.

`RestClient` có từ Spring Framework 6.1 (Spring Boot 3.2). `RestClient.Builder` mà Spring Boot inject vào ở trên cũng là pattern **Builder**. Spring dùng Builder ở nhiều chỗ: `UriComponentsBuilder`, `ResponseEntity.ok().header(...).body(...)`, `MockMvcRequestBuilders`.

### Template Method: `JdbcTemplate`, `TransactionTemplate`

`JdbcTemplate` giữ cố định phần khung của mọi thao tác JDBC, còn bạn chỉ đưa vào phần thay đổi (câu SQL, cách map dòng) qua callback:

```
Khung cố định (JdbcTemplate lo)                       Phần bạn đưa vào
───────────────────────────────────────────────       ─────────────────────
1. Lấy connection qua DataSourceUtils                  
   → đang có transaction thì DÙNG LẠI connection đó    
2. Tạo PreparedStatement, gán tham số          ◄────  SQL + tham số
3. Chạy query, duyệt ResultSet                 ◄────  RowMapper: map một dòng
4. Dịch SQLException → DataAccessException
5. Đóng ResultSet, Statement, trả connection
```

```java
// Sau
@Transactional
public VoucherReport report(LocalDate from) {
    voucherRepo.markReportGenerated(from);
    List<VoucherUsage> rows = jdbcTemplate.query("""
            SELECT code, COUNT(*) AS used
            FROM voucher_redemption
            WHERE redeemed_at >= ?
            GROUP BY code
            """,
            (rs, rowNum) -> new VoucherUsage(rs.getString("code"), rs.getLong("used")),
            from.atStartOfDay());
    return VoucherReport.of(rows);
}
```

Bước 1 là chỗ sửa bug của bản tự viết: `JdbcTemplate` lấy connection qua `DataSourceUtils`, nên nếu đang có transaction (do `JpaTransactionManager` mở) thì nó dùng chung connection đó. Query thấy được dữ liệu vừa ghi, và mỗi request chỉ giữ một connection. Lưu ý: `markReportGenerated` ở đây là một query `@Modifying`, chạy xuống DB ngay. Nếu bạn chỉ sửa field của entity thì Hibernate chưa flush, cần gọi `flush()` trước khi query bằng JDBC.

Từ Spring 6.1 có thêm `JdbcClient` với API dạng fluent: `jdbcClient.sql(...).param(from).query(VoucherUsage.class).list()`. Bên dưới nó vẫn dùng `JdbcTemplate`.

Đây là Template Method dạng **callback**: bạn truyền lambda vào chứ không kế thừa. Dạng kế thừa kinh điển thì có `OncePerRequestFilter`, với `doFilter()` là `final` (bài 53). `TransactionTemplate`, `RestTemplate`, `KafkaTemplate` cũng đi theo ý tưởng này.

### Proxy: AOP cho những việc lặp ở mọi method

Đoạn đo thời gian chép vào 12 method là một **cross-cutting concern**: việc không thuộc nghiệp vụ nhưng cần có ở nhiều chỗ. Spring giải quyết bằng proxy, đúng cơ chế đứng sau `@Transactional`:

```java
@Aspect
@Component
@Slf4j
class SlowServiceLogger {

    @Around("@within(org.springframework.stereotype.Service)")       // mọi method của class @Service
    public Object logIfSlow(ProceedingJoinPoint pjp) throws Throwable {
        long start = System.nanoTime();
        try {
            return pjp.proceed();
        } finally {
            long ms = (System.nanoTime() - start) / 1_000_000;
            if (ms > 500) {
                log.warn("Chậm: {} mất {} ms", pjp.getSignature().toShortString(), ms);
            }
        }
    }
}
```

Cần thêm `spring-boot-starter-aop`. Nếu thứ cần đo là metric chứ không phải log, Micrometer có sẵn `@Timed` (cần khai báo bean `TimedAspect`).

Vì là proxy, aspect này có đủ các giới hạn của `@Transactional` ở bài 08: gọi nội bộ qua `this` và method `private` sẽ không bị chặn. Nhiều thứ quen thuộc khác cũng là proxy: `@Cacheable`, `@Async`, `@PreAuthorize`, và cả repository của Spring Data. Bạn chỉ viết interface `VoucherRepository`, còn Spring tạo một proxy chuyển lời gọi sang `SimpleJpaRepository` hoặc sang query sinh từ tên method.

### Observer: `ApplicationEventPublisher` + `@TransactionalEventListener`

```java
public record VoucherRedeemedEvent(Long voucherId, Long userId) {}

@Service
@RequiredArgsConstructor
public class VoucherService {

    private final VoucherRepository voucherRepo;
    private final OrderService orderService;
    private final ApplicationEventPublisher events;     // ✓ không biết ai đang nghe

    @Transactional
    public void redeem(String code, Long userId) {
        Voucher v = voucherRepo.findByCodeForUpdate(code).orElseThrow();
        v.redeem(userId);
        events.publishEvent(new VoucherRedeemedEvent(v.getId(), userId));
        orderService.applyDiscount(userId, v);
    }
}

@Component
@RequiredArgsConstructor
class VoucherEmailListener {

    private final VoucherMailer mailer;

    @TransactionalEventListener                         // mặc định phase = AFTER_COMMIT
    public void on(VoucherRedeemedEvent e) {
        mailer.sendRedeemed(e.userId(), e.voucherId()); // ✓ chỉ chạy khi transaction đã commit
    }
}
```

`VoucherService` không còn giữ danh sách listener, không cần ai gọi `register()`. Thêm một việc mới sau khi dùng voucher thì chỉ cần thêm một class listener. Điều quan trọng hơn là thời điểm chạy:

| | `@EventListener` | `@TransactionalEventListener` (mặc định `AFTER_COMMIT`) |
|---|---|---|
| Chạy khi nào | Ngay lúc `publishEvent()`, cùng thread, **trong** transaction | Sau khi transaction commit thành công |
| Transaction rollback | Listener đã chạy rồi | Listener không chạy |
| Listener ném exception | Lan ra người publish, có thể làm rollback cả giao dịch | Không làm rollback được nữa, vì đã commit |
| Hợp với | Việc **phải** cùng thành công hoặc cùng thất bại với giao dịch | Việc phụ, chỉ nên làm khi giao dịch chắc chắn thành công: email, push, analytics |

Ba điểm cần nhớ với `@TransactionalEventListener`:

- Publish ngoài transaction thì listener **không chạy**, trừ khi đặt `fallbackExecution = true`.
- Listener vẫn chạy trên **cùng thread**, nên email chậm thì response của API redeem cũng chậm theo. Thêm `@Async` nếu muốn tách thread.
- Event chỉ nằm trong bộ nhớ: app chết ngay sau commit thì event mất. Việc bắt buộc phải xảy ra, như trừ tiền hay báo sang service khác, thì cần Outbox (bài 34).

Listener muốn ghi DB thì phải mở transaction mới bằng `@Transactional(propagation = REQUIRES_NEW)`. Từ Spring 6.1, đặt `@Transactional` mặc định (`REQUIRED`) lên một `@TransactionalEventListener` sẽ bị báo lỗi ngay lúc khởi động.

### Những pattern còn lại: nhận ra được là đủ

| Pattern | Ở đâu trong Spring |
|---|---|
| Front Controller | `DispatcherServlet`: mọi request đi qua một điểm vào rồi mới chia tới controller |
| Adapter | `HandlerAdapter`: giúp `DispatcherServlet` gọi được nhiều kiểu handler khác nhau |
| Chain of Responsibility | `SecurityFilterChain`, servlet `FilterChain`, `HandlerInterceptor` |
| Strategy | `PlatformTransactionManager` (JPA, JDBC, JTA), `PasswordEncoder`, `HttpMessageConverter` |
| Decorator | `ContentCachingRequestWrapper` bọc request để đọc lại body (bài 14) |

---

## 4. Code sau khi sửa

```java
@Service
@RequiredArgsConstructor
public class VoucherService {

    private final VoucherRepository voucherRepo;
    private final OrderService orderService;
    private final JdbcTemplate jdbcTemplate;
    private final ApplicationEventPublisher events;

    @Transactional
    public void redeem(String code, Long userId) {
        Voucher v = voucherRepo.findByCodeForUpdate(code)
                .orElseThrow(() -> new VoucherNotFoundException(code));
        v.redeem(userId);
        events.publishEvent(new VoucherRedeemedEvent(v.getId(), userId));
        orderService.applyDiscount(userId, v);
    }

    @Transactional
    public VoucherReport report(LocalDate from) {
        voucherRepo.markReportGenerated(from);
        List<VoucherUsage> rows = jdbcTemplate.query("""
                SELECT code, COUNT(*) AS used
                FROM voucher_redemption
                WHERE redeemed_at >= ?
                GROUP BY code
                """,
                (rs, rowNum) -> new VoucherUsage(rs.getString("code"), rs.getLong("used")),
                from.atStartOfDay());
        return VoucherReport.of(rows);
    }
    // không còn đoạn đo thời gian nào: SlowServiceLogger lo
}

@Component
@RequiredArgsConstructor
class VoucherEmailListener {

    private final VoucherMailer mailer;

    @TransactionalEventListener
    public void on(VoucherRedeemedEvent e) {
        mailer.sendRedeemed(e.userId(), e.voucherId());
    }
}

// + PartnerConfig (@Bean RestClient), PartnerApiClient (@Component), SlowServiceLogger (@Aspect) như mục 3
```

### Kiểm chứng bằng test và metric

Test bug email: giao dịch rollback thì không được gửi email.

```java
@SpringBootTest
@RecordApplicationEvents
class VoucherServiceTest {

    @Autowired VoucherService voucherService;
    @Autowired ApplicationEvents events;
    @MockitoBean VoucherMailer mailer;
    @MockitoBean OrderService orderService;

    @Test
    void redeemThanhCong_guiEmailSauCommit() {
        voucherService.redeem("SALE50", USER_ID);

        assertThat(events.stream(VoucherRedeemedEvent.class)).hasSize(1);
        verify(mailer).sendRedeemed(eq(USER_ID), any());
    }

    @Test
    void applyDiscountLoi_rollback_khongGuiEmail() {
        doThrow(new DiscountNotApplicableException()).when(orderService).applyDiscount(any(), any());

        assertThatThrownBy(() -> voucherService.redeem("SALE50", USER_ID))
                .isInstanceOf(DiscountNotApplicableException.class);

        assertThat(events.stream(VoucherRedeemedEvent.class)).hasSize(1);   // event vẫn được publish
        verifyNoInteractions(mailer);                                     // ✓ nhưng listener không chạy
    }
}
```

`@RecordApplicationEvents` có từ Spring Framework 5.3.3: nó ghi lại mọi event được publish trong test, nên kiểm tra được cả trường hợp *"event có publish nhưng listener không chạy"*. Giống bài 08, không đặt `@Transactional` lên class test này. Nếu đặt, transaction của test bao ngoài sẽ không bao giờ commit, và listener `AFTER_COMMIT` không bao giờ chạy, kể cả ở test thành công.

Với bug connection, xem metric `hikaricp.connections.active` qua Actuator trong lúc chạy load test báo cáo. Bản viết tay giữ khoảng 2 connection cho mỗi request đang chạy, còn bản `JdbcTemplate` chỉ giữ 1. Muốn chắc chắn bean thật sự được bọc proxy, gọi `AopUtils.isAopProxy(voucherService)` trong test.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Spring dùng những design pattern nào? Bạn đã tận dụng chúng thế nào?"*

> "Spring dùng rất nhiều pattern. Container là một factory lớn: `BeanFactory` tạo bean, mặc định ở scope singleton. Singleton này khác Singleton GoF: nó là một instance trên mỗi bean definition trong container, constructor vẫn public, test thay bằng mock được. `@Transactional`, `@Cacheable`, `@Async` là pattern Proxy qua AOP. `JdbcTemplate`, `TransactionTemplate` là Template Method dạng callback: Spring giữ khung lấy connection, xử lý exception, đóng tài nguyên, mình chỉ đưa SQL và `RowMapper`. Event của Spring là Observer. Ngoài ra có Front Controller là `DispatcherServlet`, Chain of Responsibility là filter chain của Security, Builder như `RestClient.builder()`.
>
> Trong dự án, em từng review một PR viết tay mấy pattern này và có 2 bug. Một là lấy connection thẳng từ `DataSource` trong method `@Transactional`, nên query không thấy dữ liệu chưa commit và mỗi request giữ 2 connection. Em đổi sang `JdbcTemplate`, vì nó lấy connection qua `DataSourceUtils` nên dùng chung với transaction. Hai là danh sách listener tự quản gửi email ngay trong transaction, nên giao dịch rollback mà khách vẫn nhận email. Em đổi sang `ApplicationEventPublisher` với `@TransactionalEventListener`, mặc định chỉ chạy sau khi commit, và viết test với `@RecordApplicationEvents` để kiểm tra trường hợp rollback."

---

## 6. Câu hỏi đào sâu

**"Bean singleton có thread-safe không?"**

> Spring không làm gì để bean thread-safe cả. Singleton chỉ có nghĩa là có một instance, và instance đó được mọi request dùng chung, trên nhiều thread cùng lúc. Bean an toàn là vì mình viết nó **stateless**: field chỉ chứa dependency `final`, còn dữ liệu của request thì đi qua tham số và biến cục bộ. Đặt một field kiểu `currentUser` hay `List` tích lũy dữ liệu vào bean singleton là lỗi kinh điển ở bài 11.

**"Spring tạo proxy bằng JDK dynamic proxy hay CGLIB?"**

> Spring Framework thuần thì dùng JDK dynamic proxy nếu bean implement interface, còn không thì dùng CGLIB. Spring Boot đặt mặc định `spring.aop.proxy-target-class=true`, nên mặc định bean được proxy bằng CGLIB, kể cả khi có interface.
>
> CGLIB tạo class con của bean, nên class `final` thì không proxy được, và method `final` thì proxy không chặn được. Repository của Spring Data là ngoại lệ: vì bạn chỉ viết interface, không có class nào để kế thừa, nên Spring dùng JDK dynamic proxy.

**"Inject một bean prototype vào bean singleton thì chuyện gì xảy ra?"**

> Bean prototype chỉ được tạo **một lần**, đúng lúc singleton được tạo và inject vào. Sau đó singleton dùng mãi instance đó, nên prototype trên thực tế thành singleton. Muốn mỗi lần dùng có một instance mới thì inject `ObjectProvider<T>` rồi gọi `getObject()` mỗi khi cần, hoặc dùng `@Lookup` method. Đây là Factory theo kiểu Spring: mình không `new` object, mà xin container một object mới.

---

## 7. Ghi nhớ nhanh

- Container là **Factory** + **Singleton** (một instance mỗi bean definition, khác GoF). Bean singleton phải **stateless**.
- `@Transactional`, `@Cacheable`, `@Async`, Spring Data repository đều là **Proxy**. Có chung giới hạn: gọi nội bộ và method `private` không qua proxy.
- `JdbcTemplate`/`TransactionTemplate` = **Template Method dạng callback**. Đừng gọi `dataSource.getConnection()` trong `@Transactional`: nó không tham gia transaction và tốn thêm một connection.
- **Observer** = `ApplicationEventPublisher`. Việc phụ (email, push) dùng `@TransactionalEventListener` (mặc định `AFTER_COMMIT`). Việc bắt buộc phải xảy ra thì dùng Outbox.
- Nhận ra thêm: Front Controller (`DispatcherServlet`), Chain of Responsibility (filter chain), Adapter (`HandlerAdapter`), Builder (`RestClient.builder()`).
- Trước khi tự viết pattern, **tìm điểm mở rộng của Spring** trước.
