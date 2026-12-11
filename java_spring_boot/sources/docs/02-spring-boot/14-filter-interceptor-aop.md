---
title: "Thêm interceptor để log request, mọi API POST báo thiếu request body"
number: 14
read_time: 11
frequency: 4
level: Mid
description: "Log mọi request mà không sửa từng controller: vì sao đọc body trong interceptor làm controller mất body, request đi qua Filter, Interceptor, AOP theo thứ tự nào, mỗi tầng thấy được gì, và chọn tầng nào cho việc nào."
tags:
  - spring
  - aop
  - logging
---

# Bài 14: Thêm interceptor để log request, mọi API POST báo thiếu request body

> **Phần 2: Spring Boot** · Thời gian đọc: ~11 phút · Stack: Java 21, Spring Boot 3.x, Spring MVC, Spring Security, Spring AOP
>
> **Sau bài này bạn trả lời được:** Filter, Interceptor và AOP khác nhau thế nào? Một request đi qua chúng theo thứ tự nào? Muốn log mọi request thì đặt ở đâu?

---

## 1. Bối cảnh

Bộ phận kiểm toán yêu cầu: *"Mọi request vào API phải được ghi lại: ai gọi, gọi gì, kết quả ra sao, mất bao lâu. Request ghi dữ liệu thì lưu cả body."* Hệ thống có khoảng 120 endpoint, không ai muốn sửa từng cái.

Một bạn viết `HandlerInterceptor`:

```java
@Component
@Slf4j
public class RequestLogInterceptor implements HandlerInterceptor {

    @Override
    public boolean preHandle(HttpServletRequest req, HttpServletResponse res, Object handler) throws IOException {
        String body = new String(req.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        log.info("{} {} user={} body={}", req.getMethod(), req.getRequestURI(), currentUserId(), body);
        req.setAttribute("startNanos", System.nanoTime());
        return true;
    }

    @Override
    public void afterCompletion(HttpServletRequest req, HttpServletResponse res, Object handler, Exception ex) {
        long ms = (System.nanoTime() - (long) req.getAttribute("startNanos")) / 1_000_000;
        log.info("{} {} → {} ({} ms)", req.getMethod(), req.getRequestURI(), res.getStatus(), ms);
    }
}
```

Deploy lên staging, mọi API `GET` vẫn chạy, nhưng **mọi API `POST`, `PUT`** đều trả `400`:

```
WARN  o.s.w.s.m.s.DefaultHandlerExceptionResolver : Resolved [org.springframework.http.converter.HttpMessageNotReadableException:
      Required request body is missing: public org.springframework.http.ResponseEntity<...>
      com.shop.order.api.OrderController.create(com.shop.order.api.CreateOrderRequest)]
```

Gỡ phần đọc body ra thì POST chạy lại. Nhưng đội kiểm toán xem log thử và hỏi tiếp: *"Sao không thấy các request bị từ chối vì sai token? Trên gateway có cả nghìn request `401` mỗi ngày, mà trong log ứng dụng không có cái nào."*

---

## 2. Vì sao xảy ra

### Body là một luồng chỉ đọc được một lần

`request.getInputStream()` là luồng byte đọc thẳng từ kết nối mạng. Đọc xong là hết, không có nút "tua lại". Interceptor đọc hết body, nên đến lượt Spring MVC dùng `HttpMessageConverter` để chuyển body thành `CreateOrderRequest` thì luồng đã rỗng.

### Request đi qua nhiều tầng, mỗi tầng thấy một phần

```
Tomcat
  │
  ▼
┌─ Servlet Filter ──────────────────────────────────────────────┐  ← thấy MỌI request,
│  (CharacterEncodingFilter, ... , Spring Security FilterChainProxy) │    request/response thô
│  Spring Security từ chối ở đây → 401/403, KHÔNG đi tiếp       │
└───────────────────────────────────────────────────────────────┘
  │
  ▼
DispatcherServlet ── tìm handler (controller method) phù hợp
  │                  không có → 404, interceptor không chạy
  ▼
┌─ HandlerInterceptor.preHandle ────────────────────────────────┐  ← biết handler là method nào,
│                                                               │    body CHƯA được đọc
└───────────────────────────────────────────────────────────────┘
  │
  ▼
Đọc body (HttpMessageConverter), validate, binding tham số
  │
  ▼
┌─ AOP proxy (@Around, @Transactional ...) ─────────────────────┐  ← thấy tham số ĐÃ chuyển thành object,
│    Controller method ──► Service (cũng có thể có AOP)         │    giá trị trả về, exception
└───────────────────────────────────────────────────────────────┘
  │
  ▼
@ExceptionHandler (nếu có lỗi) → postHandle → ghi response → afterCompletion
  │
  ▼
Các Filter chạy nốt phần sau chain.doFilter() (theo thứ tự ngược lại)
```

Request bị Spring Security từ chối dừng ở tầng Filter, nên interceptor không bao giờ thấy nó. Đó là lý do log thiếu các request `401`.

So sánh 3 tầng:

| | Filter | Interceptor | AOP |
|---|---|---|---|
| Thuộc về | Servlet API | Spring MVC | Spring (mọi bean) |
| Thấy những request nào | **Mọi** request, kể cả bị Security chặn, 404, file tĩnh | Chỉ request tìm được handler | Chỉ lời gọi đi qua proxy của bean |
| Biết handler là method nào | Không | Có (`HandlerMethod`) | Có (`JoinPoint`) |
| Thấy tham số đã parse thành object | Không | Không | **Có** |
| Đổi được request, response | **Có** (bọc wrapper) | Hạn chế | Không (đổi tham số, kết quả của method thì được) |
| Dùng cho | Log HTTP, CORS, xác thực, correlation id, nén | Kiểm tra theo handler, gắn thông tin theo controller | Audit nghiệp vụ, đo thời gian method, transaction, cache |

Quy tắc rút ra: **chọn tầng theo thông tin bạn cần. Cần thấy mọi request HTTP thô thì dùng Filter. Cần biết controller method nào xử lý thì dùng Interceptor. Cần tham số và kết quả của method nghiệp vụ thì dùng AOP.**

---

## 3. Các cách làm

### Cách A: Filter + `ContentCachingRequestWrapper` (nên dùng cho log HTTP)

Bọc request bằng `ContentCachingRequestWrapper`. Wrapper này **sao chép lại** những byte được đọc từ body trong lúc Spring MVC đọc nó. Sau khi `chain.doFilter()` chạy xong, đọc bản sao để ghi log:

```java
var wrapped = new ContentCachingRequestWrapper(request, 2_048);   // chỉ giữ tối đa 2KB
chain.doFilter(wrapped, response);
byte[] body = wrapped.getContentAsByteArray();                     // ✓ đọc SAU chain, đã có dữ liệu
```

Phải đọc **sau** `chain.doFilter()`. Đọc trước thì bộ nhớ đệm còn rỗng, vì chưa ai đọc luồng.

Nếu cần log cả response body thì dùng `ContentCachingResponseWrapper`, và **bắt buộc** gọi `wrapper.copyBodyToResponse()` ở cuối, nếu không client nhận response rỗng. Đây là lỗi hay gặp thứ hai sau lỗi đọc body.

Filter phải đặt **trước** Spring Security, để ghi được cả request `401`, `403`. Spring Security đăng ký `FilterChainProxy` với order `SecurityProperties.DEFAULT_FILTER_ORDER` (bằng `-100`), nên filter log đặt order nhỏ hơn số đó.

**Nhưng filter đứng trước Security thì làm sao biết user là ai?** Lúc filter log chạy phần sau `chain.doFilter()`, Spring Security đã dọn `SecurityContext` rồi. Cách làm: một filter nhỏ **bên trong** Security chain, đặt sau bước xác thực, ghi user id vào **attribute của request**. Attribute nằm trên chính đối tượng request, nên filter log ở ngoài vẫn đọc được sau khi chain chạy xong.

### Cách B: Interceptor cho những việc cần biết handler

Interceptor biết request sẽ do method nào xử lý, nên hợp với những việc kiểu "controller này cần gì đặc biệt". Ví dụ gắn tên nghiệp vụ vào log theo annotation trên method:

```java
@PostMapping("/{id}/cancellation")
@AuditAction("CANCEL_ORDER")
public OrderResponse cancel(...) { ... }

public class AuditActionInterceptor implements HandlerInterceptor {
    @Override
    public boolean preHandle(HttpServletRequest req, HttpServletResponse res, Object handler) {
        if (handler instanceof HandlerMethod hm && hm.hasMethodAnnotation(AuditAction.class)) {
            req.setAttribute("app.auditAction", hm.getMethodAnnotation(AuditAction.class).value());
        }
        return true;                                       // false = dừng, không gọi controller
    }
}
```

Interceptor **không được đọc body**, và không thấy request bị chặn trước `DispatcherServlet`.

### Cách C: AOP cho audit nghiệp vụ

Log HTTP trả lời câu hỏi *"request nào đã đến"*. Kiểm toán thường còn hỏi một câu khác: *"ai đã hủy đơn 981, lý do gì, lúc mấy giờ"*. Câu này nên trả lời ở tầng **nghiệp vụ**, nơi có object đã parse và có kết quả thật:

```java
@Aspect
@Component
@RequiredArgsConstructor
class BusinessAuditAspect {

    private final AuditLogRepository auditRepo;

    @AfterReturning(pointcut = "@annotation(audited)", returning = "result")
    public void audit(JoinPoint jp, Audited audited, Object result) {
        auditRepo.save(AuditLog.of(audited.action(), currentUserId(), jp.getArgs(), result));
    }
}

@Service
class CancelOrderService {
    @Audited(action = "CANCEL_ORDER")
    @Transactional
    public OrderResponse cancel(long orderId, long userId, String reason) { ... }
}
```

`@AfterReturning` chỉ chạy khi method kết thúc bình thường, nên chỉ ghi những lần hủy **thành công**. AOP chạy được cả khi `cancel()` được gọi từ job hay từ Kafka listener, không chỉ từ HTTP. Nó cũng có đủ giới hạn của proxy như bài 08: gọi nội bộ qua `this` thì không bị chặn.

### Những thứ có sẵn, đừng tự viết

- **`CommonsRequestLoggingFilter`** của Spring: log request kèm body, cấu hình bằng vài setter. Đủ cho môi trường dev, nhưng không đo thời gian xử lý, không biết user, không che dữ liệu nhạy cảm.
- **Logbook** (Zalando, `logbook-spring-boot-starter`): thư viện chuyên log HTTP, có sẵn che dữ liệu, lọc đường dẫn, định dạng JSON. Dự án lớn nên cân nhắc thay vì tự viết.
- **Actuator `httpexchanges`**: lưu vài request gần nhất trong bộ nhớ để xem nhanh. Không dùng để kiểm toán.

### So sánh các cách làm

| Cách làm | Ưu điểm | Nhược điểm | Khi nào chọn |
|---|---|---|---|
| Đọc body trong Interceptor (code ban đầu) | | Làm hỏng mọi request có body, bỏ sót request bị Security chặn | Không bao giờ |
| **Filter + `ContentCachingRequestWrapper`** | Thấy mọi request, có status thật, không ảnh hưởng controller | Phải xử lý thứ tự filter và việc lấy user id | Log truy cập HTTP |
| Interceptor | Biết handler, đọc được annotation trên method | Không thấy request bị chặn trước, không đọc được body | Logic theo từng controller: gắn tag, kiểm tra riêng |
| AOP trên service | Có object đã parse, có kết quả, chạy cho mọi nguồn gọi (HTTP, job, Kafka) | Không có thông tin HTTP, giới hạn của proxy | Audit nghiệp vụ |
| Logbook | Có sẵn che dữ liệu, lọc, nhiều định dạng | Thêm thư viện, phải học cấu hình | Dự án nhiều service, muốn thống nhất |

---

## 4. Code sau khi sửa

Filter log HTTP, đặt trước Spring Security:

```java
@Slf4j
public class RequestLoggingFilter extends OncePerRequestFilter {

    public static final String USER_ID_ATTR = "app.userId";
    private static final int MAX_BODY_BYTES = 2_048;

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        var req = new ContentCachingRequestWrapper(request, MAX_BODY_BYTES);
        long start = System.nanoTime();
        int status = HttpServletResponse.SC_INTERNAL_SERVER_ERROR;   // exception bay ra ngoài thì coi là 500
        try {
            chain.doFilter(req, response);
            status = response.getStatus();
        } finally {
            long ms = (System.nanoTime() - start) / 1_000_000;
            Object route = req.getAttribute(HandlerMapping.BEST_MATCHING_PATTERN_ATTRIBUTE);   // "/api/v1/orders/{id}"
            log.info("http method={} route={} path={} status={} durationMs={} userId={} action={} body={}",
                    req.getMethod(), route, req.getRequestURI(), status, ms,
                    req.getAttribute(USER_ID_ATTR), req.getAttribute("app.auditAction"), bodyForLog(req));
        }
    }

    private String bodyForLog(ContentCachingRequestWrapper req) {
        if (!"POST".equals(req.getMethod()) && !"PUT".equals(req.getMethod()) && !"PATCH".equals(req.getMethod())) return "-";
        if (req.getContentType() == null || !req.getContentType().startsWith(MediaType.APPLICATION_JSON_VALUE)) return "[non-json]";
        return SensitiveDataMasker.mask(new String(req.getContentAsByteArray(), StandardCharsets.UTF_8));   // bài 58
    }
}
```

Filter nhỏ trong Security chain, chỉ để ghi lại user id:

```java
public class UserIdAttributeFilter extends OncePerRequestFilter {
    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        var auth = SecurityContextHolder.getContext().getAuthentication();
        if (auth instanceof JwtAuthenticationToken jwt) {
            req.setAttribute(RequestLoggingFilter.USER_ID_ATTR, jwt.getToken().getSubject());
        }
        chain.doFilter(req, res);
    }
}
```

Đăng ký:

```java
@Configuration
class WebLoggingConfig implements WebMvcConfigurer {

    @Bean
    FilterRegistrationBean<RequestLoggingFilter> requestLoggingFilter() {
        var reg = new FilterRegistrationBean<>(new RequestLoggingFilter());
        reg.setOrder(SecurityProperties.DEFAULT_FILTER_ORDER - 10);       // chạy TRƯỚC Spring Security
        reg.addUrlPatterns("/api/*");
        return reg;
    }

    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        registry.addInterceptor(new AuditActionInterceptor()).addPathPatterns("/api/**");
    }
}

// Trong SecurityConfig (bài 13):
//   .addFilterAfter(new UserIdAttributeFilter(), BearerTokenAuthenticationFilter.class)
```

Hai filter đều được tạo bằng `new`, không đánh dấu `@Component` (xem mục 6).

Log sau khi sửa:

```
INFO  RequestLoggingFilter : http method=POST route=/api/v1/orders path=/api/v1/orders status=201 durationMs=84 userId=88123 action=null body={"items":[{"sku":"A1","qty":2}],"note":"Giao giờ hành chính"}
INFO  RequestLoggingFilter : http method=POST route=/api/v1/orders/{id}/cancellation path=/api/v1/orders/981/cancellation status=409 durationMs=21 userId=88123 action=CANCEL_ORDER body={"reason":"Khách đổi ý"}
INFO  RequestLoggingFilter : http method=GET route=null path=/api/v1/orders/981 status=401 durationMs=2 userId=null action=null body=-
```

Dòng cuối là request bị Spring Security chặn: `route` và `userId` là `null` vì request chưa tới được `DispatcherServlet`, nhưng vẫn được ghi lại. Log theo `route` (mẫu đường dẫn) thay vì `path` giúp gom thống kê: mọi đơn hàng đều là `/api/v1/orders/{id}`, không phải hàng triệu đường dẫn khác nhau. Từ Spring Boot 3.4, bật `logging.structured.format.console: ecs` để log ra JSON, dễ tìm kiếm trong ELK hay Loki (bài 64).

### Kiểm chứng: body vẫn tới controller, và request 401 vẫn được log

```java
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ExtendWith(OutputCaptureExtension.class)
class RequestLoggingFilterTest {

    @Autowired TestRestTemplate rest;

    @Test
    void postCoBody_controllerVanNhanDuoc_vaLogCoBody(CapturedOutput output) {
        var res = rest.exchange(post("/api/v1/orders").header("Authorization", "Bearer " + validToken())
                .contentType(MediaType.APPLICATION_JSON).body("""
                        {"items":[{"sku":"A1","qty":2}]}"""), OrderResponse.class);

        assertThat(res.getStatusCode().value()).isEqualTo(201);               // controller nhận đủ body
        assertThat(output).contains("route=/api/v1/orders", "status=201", "\"sku\":\"A1\"");
    }

    @Test
    void khongCoToken_bi401_vanDuocLog(CapturedOutput output) {
        rest.getForEntity("/api/v1/orders/981", String.class);
        assertThat(output).contains("path=/api/v1/orders/981", "status=401");
    }
}
```

`post(...)` ở đây là `RequestEntity.post(...)`. Test chạy với server thật (`RANDOM_PORT`) để đi qua đầy đủ filter của Tomcat, giống production.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Filter, Interceptor và AOP khác nhau thế nào? Muốn log mọi request thì bạn đặt ở đâu?"*

> "Ba tầng này nằm ở 3 chỗ khác nhau trên đường đi của request. Filter thuộc Servlet API, chạy trước `DispatcherServlet`, thấy mọi request kể cả request bị Spring Security chặn, và có thể bọc request hay response. Interceptor thuộc Spring MVC, chạy sau khi đã tìm được handler, nên biết controller method nào sẽ xử lý, nhưng lúc `preHandle` thì body chưa được đọc, và nó không thấy request bị chặn ở tầng filter. AOP bọc quanh method của bean, thấy tham số đã được parse thành object và giá trị trả về, dùng được cho cả service chứ không chỉ controller.
>
> Log truy cập HTTP thì em dùng filter, đặt trước Spring Security để có cả request `401`, `403`. Muốn log body thì em bọc bằng `ContentCachingRequestWrapper` và đọc phần đệm **sau** `chain.doFilter()`, vì body là luồng chỉ đọc được một lần. User id thì một filter nhỏ trong Security chain ghi vào attribute của request. Còn audit nghiệp vụ như ai hủy đơn nào thì em dùng AOP ở tầng service.
>
> Ở dự án trước, có bạn đọc body trong interceptor để log, và mọi API POST bị lỗi 'Required request body is missing' vì luồng đã bị đọc hết. Em chuyển sang filter với wrapper, đặt trước Security, và log thêm route theo mẫu để gom thống kê theo từng endpoint."

---

## 6. Câu hỏi đào sâu

**"Đánh dấu filter là `@Component` rồi thêm vào Security chain bằng `addFilterAfter` thì sao?"**

> Filter chạy **2 lần**. Spring Boot tự đăng ký mọi bean kiểu `Filter` thành servlet filter ở tầng Tomcat. Thêm nó vào Security chain là chạy thêm lần nữa bên trong `FilterChainProxy`. Với filter log thì log bị lặp. Với filter rate limit thì mỗi request bị trừ 2 token.
>
> Cách tránh: tạo filter bằng `new` khi đưa vào Security chain, như trong bài. Nếu filter bắt buộc là bean vì cần inject dependency, thì khai báo thêm một `FilterRegistrationBean` cho nó với `setEnabled(false)` để Boot không tự đăng ký ở tầng servlet.

**"`OncePerRequestFilter` để làm gì? Một request mà filter chạy nhiều lần được à?"**

> Được. Một request HTTP có thể đi qua filter chain nhiều lần qua các lần **dispatch** khác nhau. Ví dụ exception không được xử lý thì Tomcat forward sang `/error` (ERROR dispatch). Controller trả `CompletableFuture` hay `DeferredResult` thì khi kết quả có, request được dispatch lại (ASYNC dispatch). Filter thường sẽ chạy lại ở mỗi lần đó.
>
> `OncePerRequestFilter` đánh dấu bằng một attribute trên request để chỉ chạy **một lần**. Mặc định nó cũng bỏ qua ERROR dispatch và ASYNC dispatch (`shouldNotFilterErrorDispatch()` và `shouldNotFilterAsyncDispatch()` trả về `true`). Với filter log, đây đúng là điều mình muốn: một request, một dòng log.

**"Sao không dùng `@Around` trên mọi controller thay cho interceptor hay filter?"**

> Dùng được để đo thời gian xử lý của controller, nhưng có 2 thiếu sót. Thứ nhất, `@Around` chỉ chạy khi request tới được controller, nên giống interceptor, nó bỏ sót request bị Security chặn, request `404`, và request lỗi lúc parse body (`400`). Thứ hai, nó không biết **status code cuối cùng**. Exception ném ra từ controller sẽ được `@ExceptionHandler` chuyển thành response **sau khi** aspect đã chạy xong, nên aspect chỉ thấy exception, không biết response là `409` hay `500`. Filter đứng ngoài cùng nên thấy được status thật.

---

## 7. Ghi nhớ nhanh

- Thứ tự: **Filter → DispatcherServlet → Interceptor → (đọc body) → AOP proxy → Controller/Service**. Spring Security nằm ở tầng Filter.
- **Filter**: thấy mọi request (kể cả `401`), bọc được request/response. **Interceptor**: biết handler, chưa có body. **AOP**: có tham số đã parse và kết quả, dùng cho mọi bean.
- Body chỉ **đọc được một lần**. Log body thì dùng `ContentCachingRequestWrapper` và đọc **sau** `chain.doFilter()`. Response wrapper thì nhớ `copyBodyToResponse()`.
- Filter log đặt order **nhỏ hơn `-100`** (trước Security). Lấy user id qua attribute do một filter trong Security chain ghi vào.
- Filter là `@Component` + thêm vào Security chain thì **chạy 2 lần**. Audit nghiệp vụ dùng **AOP ở service**, không phải log HTTP.
