---
title: "Mỗi API trả lỗi một kiểu, có chỗ còn lộ cả câu SQL ra ngoài"
number: 15
read_time: 12
frequency: 4
level: Mid
description: "Gom mọi lỗi về một format bằng `@RestControllerAdvice` + `ProblemDetail`, và 2 lối ra mà advice không bắt được: lỗi ở Spring Security filter và trang `/error`. Kèm thiết kế mã lỗi, cách log lỗi cho đúng, và bẫy `@ExceptionHandler(Exception.class)` nuốt mất 403."
tags:
  - spring
  - exception-handling
  - api
---

# Bài 15: Mỗi API trả lỗi một kiểu, có chỗ còn lộ cả câu SQL ra ngoài

> **Phần 2: Spring Boot** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring MVC, Spring Security 6
>
> **Sau bài này bạn trả lời được:** Xử lý exception tập trung trong Spring Boot thế nào? Lỗi xảy ra ở filter thì sao? Exception nghiệp vụ nên thiết kế ra sao, log thế nào?

---

## 1. Bối cảnh

Team frontend gửi một danh sách, kèm câu hỏi *"rốt cuộc lỗi trả về theo format nào?"*:

```jsonc
// 1. API đơn hàng (code cũ)
{ "success": false, "code": "E1023", "message": "Order not found" }

// 2. API sản phẩm: lỗi mặc định của Spring Boot
{ "timestamp": "2026-12-11T08:12:44.120+00:00", "status": 404, "error": "Not Found", "path": "/api/v1/products/99" }

// 3. API giỏ hàng: controller tự catch rồi trả chuỗi
"Cart item not found"

// 4. API đăng ký: lỗi validation tự gom
{ "errors": { "email": "must be a well-formed email address" } }

// 5. Token hết hạn: body rỗng, chỉ có status 401
```

Cùng tuần đó, báo cáo pentest (bài 56) có một mục mức độ **trung bình**: gọi API đăng ký với email đã tồn tại thì nhận về:

```json
{
  "timestamp": "2026-12-09T03:21:07.554+00:00",
  "status": 500,
  "error": "Internal Server Error",
  "trace": "org.springframework.dao.DataIntegrityViolationException: could not execute statement [ERROR: duplicate key value violates unique constraint \"uq_user_email\"\n  Detail: Key (email)=(an@example.com) already exists.] ... \n\tat org.hibernate...",
  "message": "could not execute statement [ERROR: duplicate key value violates unique constraint ...",
  "path": "/api/v1/users"
}
```

Response lộ tên bảng, tên constraint, phiên bản thư viện, cấu trúc package. Nguyên nhân là một bạn bật `server.error.include-stacktrace: always` và `include-message: always` để debug ở máy mình, rồi commit luôn vào `application.yml` chung.

---

## 2. Vì sao xảy ra: lỗi có 3 lối ra, mỗi lối do một bộ phận khác xử lý

```
Lỗi xảy ra ở đâu                         Ai biến nó thành response

Trong Controller, Service, binding,  ──► HandlerExceptionResolver của DispatcherServlet
validation (bên trong DispatcherServlet)   ├─ @ExceptionHandler trong @RestControllerAdvice  ← (1)
                                           ├─ @ResponseStatus trên exception
                                           └─ DefaultHandlerExceptionResolver (lỗi chuẩn của MVC)

Trong Spring Security filter         ──► ExceptionTranslationFilter
(token sai, thiếu quyền ở URL)             ├─ AuthenticationEntryPoint  → 401               ← (2)
                                           └─ AccessDeniedHandler       → 403

Trong filter khác, hoặc exception    ──► Tomcat forward sang /error
không ai xử lý                             └─ BasicErrorController của Spring Boot            ← (3)
                                              (format {timestamp, status, error, path}, có thể kèm
                                               trace và message tùy server.error.include-*)
```

Code cũ chỉ lo một phần của lối (1), mỗi controller lại lo theo kiểu riêng. Lối (2) để mặc định nên trả body rỗng. Lối (3) để mặc định, và bị bật thêm stack trace.

`@RestControllerAdvice` **không** bắt được lỗi ở lối (2) và (3), vì những lỗi đó xảy ra **trước** khi request vào `DispatcherServlet`, hoặc **sau** khi nó đã ra khỏi.

Quy tắc rút ra: **mọi lỗi phải đi về cùng một format ở cả 3 lối ra. Client nhận mã lỗi ổn định và `traceId`. Chi tiết kỹ thuật (stack trace, câu SQL, tên class) chỉ nằm trong log.**

---

## 3. Cách làm

### Bước 1: Thiết kế mã lỗi và exception nghiệp vụ

Mỗi lỗi nghiệp vụ có một **mã ổn định**: client dựa vào mã để xử lý (hiện popup, chuyển trang), không dựa vào câu chữ. Gom vào một enum, kèm status HTTP:

```java
public enum ErrorCode {
    VALIDATION_FAILED(HttpStatus.BAD_REQUEST, "Dữ liệu không hợp lệ"),
    UNAUTHENTICATED(HttpStatus.UNAUTHORIZED, "Bạn cần đăng nhập"),
    FORBIDDEN(HttpStatus.FORBIDDEN, "Bạn không có quyền thực hiện thao tác này"),
    ORDER_NOT_FOUND(HttpStatus.NOT_FOUND, "Không tìm thấy đơn hàng"),
    ORDER_NOT_CANCELLABLE(HttpStatus.CONFLICT, "Đơn hàng không thể hủy ở trạng thái hiện tại"),
    EMAIL_ALREADY_USED(HttpStatus.CONFLICT, "Email đã được sử dụng"),
    VOUCHER_EXPIRED(HttpStatus.UNPROCESSABLE_ENTITY, "Mã giảm giá đã hết hạn"),
    DATA_CONFLICT(HttpStatus.CONFLICT, "Dữ liệu bị trùng hoặc xung đột"),
    INTERNAL_ERROR(HttpStatus.INTERNAL_SERVER_ERROR, "Có lỗi xảy ra, vui lòng thử lại sau");

    private final HttpStatus status;
    private final String defaultMessage;
    // constructor, getter
}

public class BusinessException extends RuntimeException {      // unchecked: không dính bẫy rollback (bài 08)

    private final ErrorCode code;
    private final Map<String, Object> details;

    public BusinessException(ErrorCode code, String detail, Map<String, Object> details) {
        super(detail);
        this.code = code;
        this.details = Map.copyOf(details);
    }

    public BusinessException(ErrorCode code, String detail) { this(code, detail, Map.of()); }
    // getter
}

// Dùng:
throw new BusinessException(ErrorCode.ORDER_NOT_CANCELLABLE,
        "Order %d is already %s".formatted(order.getId(), order.getStatus()),
        Map.of("currentStatus", order.getStatus()));
```

Không cần tạo một class exception riêng cho mỗi lỗi. Một `BusinessException` kèm `ErrorCode` là đủ cho phần lớn trường hợp. Chỉ tạo class riêng khi code cần `catch` riêng loại lỗi đó.

### Bước 2: Lối (1), `@RestControllerAdvice` kế thừa `ResponseEntityExceptionHandler`

`ResponseEntityExceptionHandler` đã xử lý sẵn khoảng 15 loại exception chuẩn của Spring MVC (sai method, sai `Content-Type`, thiếu tham số, body không đọc được, không tìm thấy đường dẫn...) và trả về `ProblemDetail`. Kế thừa nó thì chỉ cần thêm phần riêng của mình:

- `BusinessException` → status theo `ErrorCode`.
- `MethodArgumentNotValidException` (validation của `@Valid @RequestBody`) → `400` kèm danh sách field lỗi.
- `DataIntegrityViolationException` → `409` với thông báo chung, không lộ câu SQL. Lý tưởng nhất là service tự kiểm tra (email đã tồn tại) rồi ném `BusinessException(EMAIL_ALREADY_USED)`. Handler này chỉ là lưới an toàn cho trường hợp 2 request đăng ký cùng email cùng lúc.
- `Exception` → `500`, thông báo chung, **log đầy đủ** stack trace.

> **Bẫy `@ExceptionHandler(Exception.class)`.** `@PreAuthorize` trên controller hay service ném `AccessDeniedException` **bên trong** `DispatcherServlet`, nên nó rơi vào advice trước khi tới được Spring Security. Có handler bắt `Exception` mà không có handler riêng cho `AccessDeniedException` thì mọi lỗi thiếu quyền thành `500`. Phải khai báo handler cho `AccessDeniedException` (và `AuthenticationException`) trả đúng `403`/`401`.

### Bước 3: Lối (2), lỗi trong Spring Security

Lỗi xác thực ở tầng filter do `AuthenticationEntryPoint` xử lý, lỗi thiếu quyền theo URL do `AccessDeniedHandler` xử lý. Viết 2 class này để trả về cùng format. Với Resource Server (bài 13), nên **giữ lại** hành vi của `BearerTokenAuthenticationEntryPoint` (nó đặt header `WWW-Authenticate` theo chuẩn), rồi chỉ ghi thêm body.

### Bước 4: Lối (3), trang `/error` và cấu hình `server.error`

```yaml
server:
  error:
    include-stacktrace: never      # mặc định đã là never, đừng bật ở file chung
    include-message: never
    include-binding-errors: never
```

Cấu hình debug nếu cần thì để trong `application-local.yml`, không bao giờ trong `application.yml` dùng chung.

Muốn `/error` trả đúng format chung thì khai báo một bean implement `ErrorController`. Spring Boot thấy đã có bean này thì không tạo `BasicErrorController` nữa.

Một chi tiết của Spring Security 6: mặc định nó kiểm tra quyền **cả với ERROR dispatch**. User chưa đăng nhập gặp lỗi `500` thì Tomcat forward sang `/error`, và Security chặn `/error` vì chưa đăng nhập, nên client nhận `401` thay vì lỗi thật. Phải cho phép `/error`: `.requestMatchers("/error").permitAll()`.

### Bước 5: Log lỗi cho đúng

| Loại lỗi | Mức log | Kèm stack trace? |
|---|---|---|
| Validation (`400`) | `DEBUG` hoặc không log | Không |
| Lỗi nghiệp vụ dự kiến (`404`, `409`, `422`) | `INFO` hoặc `WARN` | Không |
| Thiếu quyền (`403`) | `WARN` (có thể là dấu hiệu dò quyền) | Không |
| Lỗi không mong đợi (`500`) | `ERROR` | **Có**, đúng một lần |

Chỉ log ở **một chỗ**: handler cuối cùng. Kiểu `catch (e) { log.error(..., e); throw e; }` ở từng tầng làm một lỗi xuất hiện 4 lần trong log, mỗi lần một đoạn stack trace dài. Response nào cũng kèm `traceId`. Khách gửi ảnh chụp màn hình có `traceId` thì tìm ra ngay đúng dòng log (bài 64).

### Lỗi nào đi lối nào

| Exception | Xảy ra ở | Xử lý bởi | Status |
|---|---|---|---|
| `BusinessException` | Service | Advice | Theo `ErrorCode` |
| `MethodArgumentNotValidException` | Binding `@Valid @RequestBody` | Advice (override từ `ResponseEntityExceptionHandler`) | `400` |
| `HttpMessageNotReadableException` | Đọc body | `ResponseEntityExceptionHandler` | `400` |
| `NoResourceFoundException` | Đường dẫn không tồn tại (Spring 6.1+) | `ResponseEntityExceptionHandler` | `404` |
| `AccessDeniedException` từ `@PreAuthorize` | Bên trong `DispatcherServlet` | **Advice** (phải khai báo riêng) | `403` |
| Token sai hoặc hết hạn | `BearerTokenAuthenticationFilter` | `AuthenticationEntryPoint` | `401` |
| Thiếu quyền theo URL (`hasRole`) | `AuthorizationFilter` | `AccessDeniedHandler` | `403` |
| Exception trong filter tự viết | Filter | `/error` → `ErrorController` | `500` |

---

## 4. Code sau khi sửa

Hàm dựng `ProblemDetail` dùng chung cho cả 3 lối:

```java
public final class Problems {

    public static ProblemDetail of(ErrorCode code, String detail) {
        var pd = ProblemDetail.forStatusAndDetail(code.status(), detail != null ? detail : code.defaultMessage());
        pd.setType(URI.create("https://api.shop.vn/problems/" + code.name().toLowerCase().replace('_', '-')));
        pd.setTitle(code.defaultMessage());
        pd.setProperty("code", code.name());
        pd.setProperty("traceId", MDC.get("traceId"));          // Micrometer Tracing đặt sẵn trong MDC (bài 64)
        return pd;
    }
}
```

Lối (1):

```java
@RestControllerAdvice
@Slf4j
class GlobalExceptionHandler extends ResponseEntityExceptionHandler {

    @ExceptionHandler(BusinessException.class)
    ResponseEntity<ProblemDetail> business(BusinessException e) {
        log.info("Business error {}: {}", e.code(), e.getMessage());
        ProblemDetail pd = Problems.of(e.code(), e.getMessage());
        e.details().forEach(pd::setProperty);
        return ResponseEntity.status(e.code().status()).body(pd);
    }

    @ExceptionHandler(AccessDeniedException.class)                         // ✓ trước handler Exception
    ResponseEntity<ProblemDetail> accessDenied(AccessDeniedException e) {
        log.warn("Access denied: {}", e.getMessage());
        return ResponseEntity.status(HttpStatus.FORBIDDEN).body(Problems.of(ErrorCode.FORBIDDEN, null));
    }

    @ExceptionHandler(DataIntegrityViolationException.class)
    ResponseEntity<ProblemDetail> dataConflict(DataIntegrityViolationException e) {
        log.warn("Data integrity violation: {}", e.getMostSpecificCause().getMessage());   // chi tiết chỉ ở log
        return ResponseEntity.status(HttpStatus.CONFLICT).body(Problems.of(ErrorCode.DATA_CONFLICT, null));
    }

    @ExceptionHandler(Exception.class)
    ResponseEntity<ProblemDetail> unexpected(Exception e, HttpServletRequest req) {
        log.error("Unhandled error on {} {}", req.getMethod(), req.getRequestURI(), e);    // stack trace, đúng 1 lần
        return ResponseEntity.internalServerError().body(Problems.of(ErrorCode.INTERNAL_ERROR, null));
    }

    @Override
    protected ResponseEntity<Object> handleMethodArgumentNotValid(MethodArgumentNotValidException ex,
            HttpHeaders headers, HttpStatusCode status, WebRequest request) {
        ProblemDetail pd = Problems.of(ErrorCode.VALIDATION_FAILED, null);
        pd.setProperty("errors", ex.getBindingResult().getFieldErrors().stream()
                .map(fe -> Map.of(
                        "field", fe.getField(),
                        "message", Objects.requireNonNullElse(fe.getDefaultMessage(), "invalid")))
                .toList());                                                    // không trả rejectedValue: có thể là mật khẩu
        return ResponseEntity.badRequest().body(pd);
    }

    @Override                                                                 // thêm code + traceId cho các lỗi MVC chuẩn
    protected ResponseEntity<Object> handleExceptionInternal(Exception ex, Object body, HttpHeaders headers,
            HttpStatusCode statusCode, WebRequest request) {
        if (body instanceof ProblemDetail pd && pd.getProperties() == null) {
            HttpStatus status = HttpStatus.resolve(statusCode.value());
            pd.setProperty("code", status != null ? status.name() : "ERROR");
            pd.setProperty("traceId", MDC.get("traceId"));
        }
        return super.handleExceptionInternal(ex, body, headers, statusCode, request);
    }
}
```

Lối (2), dùng lại hành vi chuẩn của Resource Server rồi ghi thêm body:

```java
@Component
@RequiredArgsConstructor
class ProblemAuthenticationEntryPoint implements AuthenticationEntryPoint {

    private final AuthenticationEntryPoint bearer = new BearerTokenAuthenticationEntryPoint();
    private final ObjectMapper json;

    @Override
    public void commence(HttpServletRequest req, HttpServletResponse res, AuthenticationException ex) throws IOException {
        bearer.commence(req, res, ex);                                         // status 401 + WWW-Authenticate
        res.setContentType(MediaType.APPLICATION_PROBLEM_JSON_VALUE);
        json.writeValue(res.getOutputStream(), Problems.of(ErrorCode.UNAUTHENTICATED, null));
    }
}

@Component
@RequiredArgsConstructor
class ProblemAccessDeniedHandler implements AccessDeniedHandler {

    private final AccessDeniedHandler bearer = new BearerTokenAccessDeniedHandler();
    private final ObjectMapper json;

    @Override
    public void handle(HttpServletRequest req, HttpServletResponse res, AccessDeniedException ex) throws IOException {
        bearer.handle(req, res, ex);                                           // status 403 + WWW-Authenticate
        res.setContentType(MediaType.APPLICATION_PROBLEM_JSON_VALUE);
        json.writeValue(res.getOutputStream(), Problems.of(ErrorCode.FORBIDDEN, null));
    }
}

// Trong SecurityConfig (bài 13):
//   .authorizeHttpRequests(auth -> auth.requestMatchers("/error").permitAll() ...)
//   .oauth2ResourceServer(o -> o.jwt(...).authenticationEntryPoint(entryPoint).accessDeniedHandler(deniedHandler))
//   .exceptionHandling(e -> e.authenticationEntryPoint(entryPoint).accessDeniedHandler(deniedHandler))
```

Lối (3):

```java
@RestController
@Slf4j
class ApiErrorController implements ErrorController {

    @RequestMapping("/error")
    ResponseEntity<ProblemDetail> error(HttpServletRequest req) {
        Object code = req.getAttribute(RequestDispatcher.ERROR_STATUS_CODE);
        HttpStatus status = HttpStatus.resolve(code instanceof Integer i ? i : 500);
        if (status == null) status = HttpStatus.INTERNAL_SERVER_ERROR;

        if (status.is5xxServerError()) {
            log.error("Error dispatch for {}", req.getAttribute(RequestDispatcher.ERROR_REQUEST_URI),
                    (Throwable) req.getAttribute(RequestDispatcher.ERROR_EXCEPTION));
        }
        ErrorCode errorCode = status.is5xxServerError() ? ErrorCode.INTERNAL_ERROR : ErrorCode.VALIDATION_FAILED;
        ProblemDetail pd = Problems.of(errorCode, null);
        pd.setStatus(status.value());
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_PROBLEM_JSON).body(pd);
    }
}
```

Ở lối (3), `4xx` hiếm khi xảy ra (phần lớn đã được xử lý ở lối 1 và 2), nên ví dụ gom chung về `VALIDATION_FAILED` cho gọn. Cần chi tiết hơn thì ánh xạ thêm từng status.

Response thống nhất ở cả 3 lối:

```json
{
  "type": "https://api.shop.vn/problems/email-already-used",
  "title": "Email đã được sử dụng",
  "status": 409,
  "detail": "Email đã được sử dụng",
  "instance": "/api/v1/users",
  "code": "EMAIL_ALREADY_USED",
  "traceId": "6f1c2a9e8b7d4c3a"
}
```

### Kiểm chứng: test cả 3 lối, và kiểm tra không lộ gì

```java
@SpringBootTest
@AutoConfigureMockMvc
class ErrorFormatTest {

    @Autowired MockMvc mvc;
    @MockitoBean UserService userService;

    @Test
    void validation_tra400_kemDanhSachField() throws Exception {
        mvc.perform(post("/api/v1/users").with(jwt()).contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"email": "khong-phai-email", "password": "123"}"""))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_FAILED"))
                .andExpect(jsonPath("$.errors[*].field", hasItems("email", "password")))
                .andExpect(content().string(not(containsString("123"))));       // không trả lại giá trị đã gửi
    }

    @Test
    void loiKhongMongDoi_tra500_khongLoChiTiet() throws Exception {
        when(userService.register(any())).thenThrow(new IllegalStateException("connection to 10.0.3.5:5432 refused"));

        mvc.perform(post("/api/v1/users").with(jwt()).contentType(MediaType.APPLICATION_JSON)
                        .content(validRegisterJson()))
                .andExpect(status().isInternalServerError())
                .andExpect(jsonPath("$.code").value("INTERNAL_ERROR"))
                .andExpect(jsonPath("$.trace").doesNotExist())
                .andExpect(content().string(not(containsString("10.0.3.5"))));
    }

    @Test
    void khongCoToken_tra401_cungFormat() throws Exception {
        mvc.perform(get("/api/v1/orders"))
                .andExpect(status().isUnauthorized())
                .andExpect(header().exists("WWW-Authenticate"))
                .andExpect(jsonPath("$.code").value("UNAUTHENTICATED"));
    }

    @Test
    void preAuthorizeTuChoi_tra403_khongPhai500() throws Exception { ... }
}
```

Thêm một test kiểm tra cấu hình: chạy app với profile `prod` rồi đảm bảo `server.error.include-stacktrace` bằng `never`. Lỗi trong bối cảnh đến từ cấu hình, không phải từ code, nên test code không bắt được nó.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Bạn xử lý exception tập trung trong Spring Boot thế nào?"*

> "Em dùng `@RestControllerAdvice` kế thừa `ResponseEntityExceptionHandler`, để các lỗi chuẩn của Spring MVC như sai kiểu tham số hay body không đọc được đã có sẵn handler. Format lỗi là Problem Details, Spring 6 có sẵn `ProblemDetail`, kèm `code` ổn định để client xử lý và `traceId` để tra log. Exception nghiệp vụ là một `BusinessException` unchecked kèm enum `ErrorCode` chứa status HTTP, không cần mỗi lỗi một class.
>
> Nhưng advice chỉ bắt được lỗi xảy ra bên trong `DispatcherServlet`. Lỗi xác thực ở Spring Security filter thì em xử lý bằng `AuthenticationEntryPoint` và `AccessDeniedHandler`, ghi ra cùng format. Lỗi trong các filter khác thì đi qua `/error`, nên em khai báo một `ErrorController` riêng và đặt `server.error.include-stacktrace: never`. Thêm 2 chi tiết: phải có handler riêng cho `AccessDeniedException`, nếu không handler `Exception` sẽ biến lỗi của `@PreAuthorize` thành `500`. Và phải cho phép `/error` trong Security, nếu không lỗi thật bị che thành `401`.
>
> Về log, lỗi nghiệp vụ em log ở mức `INFO` không kèm stack trace, lỗi không mong đợi log `ERROR` kèm stack trace đúng một lần ở handler cuối. Ở dự án trước, API trả lỗi theo 5 kiểu khác nhau, và có chỗ lộ cả câu SQL lẫn stack trace vì ai đó bật `include-stacktrace` trong cấu hình chung. Sau khi gom về một chỗ, frontend chỉ cần một hàm xử lý lỗi, và lần pentest sau không còn mục nào về lộ thông tin."

---

## 6. Câu hỏi đào sâu

**"Dùng exception cho lỗi nghiệp vụ có tốn hiệu năng không? Có nên trả về kiểu `Result` thay vì ném exception?"**

> Phần tốn nhất của exception là chụp stack trace (`fillInStackTrace`), nhất là khi stack sâu như ứng dụng Spring. Với lỗi nghiệp vụ xảy ra vài lần mỗi giây thì chi phí này không đáng kể so với một câu query. Nếu một lỗi xảy ra rất thường xuyên, ví dụ kiểm tra tồn kho trong flash sale, có thể tắt việc chụp stack trace bằng constructor `RuntimeException(message, cause, enableSuppression, writableStackTrace)` với `writableStackTrace = false`. Đổi lại, lúc debug sẽ không biết exception được ném từ đâu.
>
> Kiểu `Result` (hoặc sealed interface như bài 53) hợp khi lỗi là **một kết quả bình thường** mà code gọi phải xử lý ngay, ví dụ "không đủ tiền" trong luồng thanh toán của bài 34. Còn lỗi cần dừng toàn bộ request và trả về client thì exception gọn hơn, vì nó tự đi qua mọi tầng tới advice mà không phải trả ngược qua từng tầng.

**"Lỗi trong `@Async`, `@Scheduled` hay Kafka listener thì `@RestControllerAdvice` có bắt được không?"**

> Không, vì không có request HTTP nào cả. Method `@Async` trả `void` mà ném exception thì lỗi đi vào `AsyncUncaughtExceptionHandler`, mặc định chỉ ghi log. Method trả `CompletableFuture` thì lỗi nằm trong future, bên gọi phải tự xử lý. `@Scheduled` lỗi thì `TaskScheduler` ghi log rồi lần sau vẫn chạy tiếp. Kafka listener thì do error handler của container xử lý, như `DefaultErrorHandler` với retry và DLT ở bài 38. Mỗi loại cần cấu hình riêng, ít nhất là để lỗi được log ở mức `ERROR` và có cảnh báo, không bị nuốt mất.

**"Thông báo lỗi trả tiếng Việt, hay để frontend tự dịch?"**

> Em trả cả hai thứ. `code` là thứ ổn định để frontend xử lý và tự hiển thị theo ngôn ngữ của nó. `title`, `detail` là câu chữ mặc định để dùng khi frontend chưa có bản dịch cho mã đó, và để đối tác hay dev đọc khi debug. Nếu backend phải trả nhiều ngôn ngữ thì dùng `MessageSource` của Spring, chọn ngôn ngữ theo header `Accept-Language`. Với các exception dạng `ErrorResponse` của Spring 6 (những exception mà `ResponseEntityExceptionHandler` xử lý), `title` và `detail` cũng lấy được từ `MessageSource`. Điều quan trọng là frontend **không bao giờ** được so sánh chuỗi thông báo để quyết định xử lý, vì sửa một chữ là hỏng.

---

## 7. Ghi nhớ nhanh

- Lỗi có **3 lối ra**: advice (bên trong `DispatcherServlet`), `AuthenticationEntryPoint`/`AccessDeniedHandler` (Spring Security filter), `/error` (filter khác, lỗi không ai xử lý). Cả 3 phải cùng **một format**.
- `@RestControllerAdvice` kế thừa **`ResponseEntityExceptionHandler`**, trả **`ProblemDetail`** + `code` ổn định + `traceId`. `BusinessException` unchecked + enum `ErrorCode`.
- Có handler `Exception` thì phải có handler **`AccessDeniedException`**, nếu không `@PreAuthorize` thành `500`. Cho phép **`/error`** trong Security 6.
- `server.error.include-stacktrace/message: never` ở cấu hình chung. **Không trả** stack trace, câu SQL, giá trị người dùng gửi lên.
- Log **một lần** ở handler cuối: nghiệp vụ `INFO` không stack trace, lỗi bất ngờ `ERROR` có stack trace.
