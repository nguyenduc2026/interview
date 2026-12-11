---
title: "User A nhìn thấy dữ liệu của user B"
number: 11
read_time: 10
frequency: 4
level: Mid
description: "Bean singleton giữ state theo request: lỗi lộ dữ liệu chỉ xảy ra lúc đông người. Vì sao bean Spring không tự thread-safe, prototype không cứu được, `ThreadLocal` quên `remove()`, và cách chặn bằng test."
tags:
  - spring
  - concurrency
  - security
---

# Bài 11: User A nhìn thấy dữ liệu của user B

> **Phần 2: Spring Boot** · Thời gian đọc: ~10 phút · Stack: Java 21, Spring Boot 3.x, Spring Security, JUnit 5, ArchUnit
>
> **Sau bài này bạn trả lời được:** Bean trong Spring có thread-safe không? Các bean scope khác nhau thế nào? Inject bean prototype vào singleton thì chuyện gì xảy ra? Dùng `ThreadLocal` có rủi ro gì?

---

## 1. Bối cảnh

Một buổi tối có đợt khuyến mãi, hotline nhận được cuộc gọi:

> "Tôi vào trang **Tài khoản của tôi** thì thấy tên, số điện thoại và đơn hàng của một người khác."

Đây là sự cố lộ dữ liệu cá nhân, mức nghiêm trọng cao nhất. Team kiểm tra ngay:

- Log không có exception nào.
- Đăng nhập thử bằng tài khoản của khách thì thấy đúng dữ liệu của họ.
- Ở local và staging không ai tái hiện được.

Dùng `git log` xem lại thì tuần trước có một PR tên là *"Refactor ProfileService cho dễ đọc"*. Method dài 80 dòng được tách thành 3 method nhỏ. Để "khỏi phải truyền tham số qua lại", biến local được chuyển thành field:

```java
@Service
@RequiredArgsConstructor
public class ProfileService {

    private final UserRepository userRepo;
    private final OrderRepository orderRepo;

    private User user;                        // ✗ dữ liệu của request nằm trong field
    private List<Order> recentOrders;         // ✗

    public ProfileResponse getMyProfile(Long userId) {
        this.user = userRepo.findById(userId).orElseThrow();
        loadRecentOrders();
        return buildResponse();
    }

    private void loadRecentOrders() {
        this.recentOrders = orderRepo.findTop5ByCustomerIdOrderByCreatedAtDesc(user.getId());
    }

    private ProfileResponse buildResponse() {
        return new ProfileResponse(user.getId(), user.getFullName(), user.getPhone(),
                recentOrders.stream().map(OrderBrief::from).toList());
    }
}
```

```java
@GetMapping("/api/me/profile")
public ProfileResponse myProfile(@AuthenticationPrincipal AppUser principal) {
    return profileService.getMyProfile(principal.id());      // userId lấy từ token, đúng
}
```

Controller lấy `userId` từ token, nên phần xác thực không sai. Review PR cũng không ai thấy gì: code gọn hơn, test vẫn pass.

---

## 2. Vì sao xảy ra: một object, hàng trăm thread

Bean Spring mặc định có scope **singleton**: cả ứng dụng chỉ có **một** object `ProfileService`. Còn Tomcat xử lý mỗi request trên một thread riêng, mặc định tối đa 200 thread (`server.tomcat.threads.max`). Vậy là 200 thread dùng chung một object.

Biến local và tham số nằm trên **stack của từng thread**, nên không ai đụng ai. Còn field nằm trong object trên **heap**, nên tất cả thread cùng đọc và ghi vào đúng một chỗ.

Hai khách bấm vào trang cùng lúc:

```
Thread 1 (user A)                          Thread 2 (user B)
─────────────────                          ─────────────────
this.user = A
                                           this.user = B            ← ghi đè
loadRecentOrders()  → đơn của B ✗
                                           loadRecentOrders() → đơn của B
buildResponse()     → tên B, đơn B ✗       buildResponse()    → tên B, đơn B
```

User A nhận về toàn bộ dữ liệu của user B. Tùy thời điểm xen kẽ mà còn có thể ra kết quả "lai": tên của A nhưng đơn hàng của B.

Vì sao chỉ xảy ra lúc đông người:

- Ở local chỉ có một người test, không bao giờ có 2 request chồng lên nhau.
- Khoảng hở giữa `this.user = ...` và `buildResponse()` chỉ vài ms (một câu query). Phải có 2 request rơi đúng vào khoảng đó, mà điều này chỉ hay xảy ra khi có vài trăm request mỗi giây.
- Không có exception nào, vì code chạy "đúng" theo logic của nó. Chỉ là dữ liệu sai.

> Bật Virtual Threads (`spring.threads.virtual.enabled=true`, từ Spring Boot 3.2) thì mỗi request có một virtual thread riêng, nhưng **vẫn dùng chung một bean**. Lỗi không mất đi, chỉ là có thể xảy ra nhiều hơn vì xử lý được nhiều request đồng thời hơn.

Spring **không** làm bean của bạn thread-safe. Singleton chỉ có nghĩa là "một instance trong container", không hứa hẹn gì về đa luồng.

Quy tắc rút ra: **bean singleton chỉ giữ những thứ không đổi theo request (dependency, config, để `final`). Dữ liệu của request phải đi bằng tham số và biến local.**

---

## 3. Các cách sửa

### Cách A: Đưa state về tham số và biến local (nên dùng)

```java
// Trước
private User user;
private List<Order> recentOrders;

public ProfileResponse getMyProfile(Long userId) {
    this.user = userRepo.findById(userId).orElseThrow();
    loadRecentOrders();
    return buildResponse();
}

// Sau
public ProfileResponse getMyProfile(Long userId) {
    User user = userRepo.findById(userId).orElseThrow();          // ✓ biến local, nằm trên stack
    List<Order> recentOrders = loadRecentOrders(user);
    return buildResponse(user, recentOrders);
}

private List<Order> loadRecentOrders(User user) { ... }
private ProfileResponse buildResponse(User user, List<Order> orders) { ... }
```

Nếu phải truyền quá nhiều tham số qua các method nhỏ thì gom chúng vào một `record` tạo mới cho mỗi lần gọi:

```java
private record ProfileContext(User user, List<Order> recentOrders, MembershipTier tier) {}
```

Mỗi request có một `ProfileContext` riêng, không thread nào thấy context của thread khác.

### Cách B: Cần "user hiện tại" ở nhiều tầng thì dùng thứ có sẵn

Nhiều khi lý do chuyển sang field là vì tầng nào cũng cần biết user hiện tại. Spring Security đã giải bài này: `SecurityContextHolder` lưu thông tin đăng nhập theo **từng thread** (mặc định dùng `ThreadLocal`), và tự dọn khi request kết thúc.

```java
// Ở controller
public ProfileResponse myProfile(@AuthenticationPrincipal AppUser principal) { ... }

// Ở tầng sâu hơn, nếu thật sự cần
var auth = SecurityContextHolder.getContext().getAuthentication();
```

Ưu tiên lấy ở controller rồi truyền xuống bằng tham số: code dễ test hơn và không phụ thuộc ngầm vào thread hiện tại.

### Cách C: `@RequestScope` khi muốn có một bean riêng cho mỗi request

```java
@Component
@RequestScope                    // mỗi HTTP request một instance, kèm scoped proxy
public class RequestContext {
    private String tenantId;
    private String clientIp;
    // getter/setter
}
```

Inject `RequestContext` vào singleton thì Spring inject một **proxy**. Mỗi lần gọi method trên proxy, nó tìm đúng instance của request hiện tại. Cách này dùng được, nhưng có giới hạn: gọi ngoài HTTP request (job `@Scheduled`, method `@Async`, consumer Kafka) là văng lỗi:

```
ScopeNotActiveException: Error creating bean with name 'scopedTarget.requestContext':
Scope 'request' is not active for the current thread
```

### Tự viết `ThreadLocal`: được, nhưng phải dọn

```java
public final class CurrentTenant {
    private static final ThreadLocal<String> HOLDER = new ThreadLocal<>();
    public static void set(String id) { HOLDER.set(id); }
    public static String get() { return HOLDER.get(); }
    public static void clear() { HOLDER.remove(); }
}

// Trong một Filter
try {
    CurrentTenant.set(resolveTenant(request));
    chain.doFilter(request, response);
} finally {
    CurrentTenant.clear();                 // ✓ BẮT BUỘC
}
```

> Quên `remove()` thì giá trị còn nằm lại trên thread. Thread của Tomcat được **dùng lại** cho request sau, nên request của user B có thể đọc được tenant hay user của user A. Triệu chứng y hệt bài này, chỉ là nguyên nhân khác. `ThreadLocal` cũng không tự đi theo sang thread của `@Async`.

### Bảng tóm tắt các scope

| Scope | Số instance | Dùng khi |
|---|---|---|
| `singleton` (mặc định) | 1 cho cả container | Gần như mọi `@Service`, `@Repository`, `@Controller`. Phải stateless |
| `prototype` | Mỗi lần **xin** từ container một instance mới | Object có state, ngắn hạn, cần Spring inject dependency |
| `request` | 1 cho mỗi HTTP request | Context của request (tenant, IP, trace) |
| `session` | 1 cho mỗi HTTP session | Ứng dụng có session phía server, ít gặp với REST API stateless |

Với state **dùng chung có chủ đích** giữa các request, như bộ đếm hay cache trong bộ nhớ, thì để ở singleton là đúng. Nhưng phải dùng cấu trúc thread-safe: `AtomicLong`, `ConcurrentHashMap`, Caffeine (bài 02).

---

## 4. Code sau khi sửa

```java
@Service
@RequiredArgsConstructor
public class ProfileService {

    private final UserRepository userRepo;           // ✓ chỉ còn dependency, đều final
    private final OrderRepository orderRepo;

    public ProfileResponse getMyProfile(Long userId) {
        User user = userRepo.findById(userId).orElseThrow();
        List<Order> recentOrders = orderRepo.findTop5ByCustomerIdOrderByCreatedAtDesc(userId);
        return buildResponse(user, recentOrders);
    }

    private ProfileResponse buildResponse(User user, List<Order> recentOrders) {
        return new ProfileResponse(user.getId(), user.getFullName(), user.getPhone(),
                recentOrders.stream().map(OrderBrief::from).toList());
    }
}
```

### Kiểm chứng: tái hiện bằng test đồng thời

Lỗi race condition không tái hiện được bằng cách bấm tay. Phải bắn nhiều request song song rồi kiểm tra từng kết quả:

```java
@SpringBootTest
class ProfileServiceConcurrencyTest {

    @Autowired ProfileService profileService;

    @Test
    void nhieuNguoiCungLuc_moiNguoiChiThayDuLieuCuaMinh() {
        List<Long> userIds = List.of(USER_A, USER_B, USER_C);        // seed sẵn
        var wrong = new AtomicInteger();

        try (var executor = Executors.newVirtualThreadPerTaskExecutor()) {
            for (int i = 0; i < 3_000; i++) {
                Long userId = userIds.get(i % userIds.size());
                executor.submit(() -> {
                    var res = profileService.getMyProfile(userId);
                    if (!res.userId().equals(userId)) wrong.incrementAndGet();
                });
            }
        }   // close() chờ mọi task chạy xong

        assertThat(wrong.get()).isZero();
    }
}
```

Với code cũ, test này thường đỏ: khoảng vài chục response trả về sai user trên 3.000 lượt (con số dao động mỗi lần). Với code mới thì luôn là 0.

> Test race condition chỉ bắt được lỗi **với xác suất cao**, không chắc chắn 100%. Muốn chặn từ gốc thì thêm một luật kiểm tra cấu trúc code.

Dùng ArchUnit để CI chặn mọi field không `final` trong `@Service`:

```java
@AnalyzeClasses(packages = "com.shop")
class ArchitectureTest {

    @ArchTest
    static final ArchRule serviceKhongGiuState = fields()
            .that().areDeclaredInClassesThat().areAnnotatedWith(Service.class)
            .should().beFinal()
            .because("bean singleton dùng chung giữa các thread, không được giữ state theo request");
}
```

PR refactor ban đầu sẽ bị CI chặn ngay, với thông báo chỉ rõ field `user` và `recentOrders`.

> `final` chưa phải là bảo đảm tuyệt đối: một field `final List<...>` vẫn có thể bị `add()` từ nhiều thread. Luật này bắt được lỗi hay gặp nhất, còn lại vẫn cần review.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Bean trong Spring có thread-safe không?"*

> "Không tự động. Bean mặc định là singleton: cả container chỉ có một instance, và mọi request trên mọi thread đều gọi vào cùng instance đó. Spring không đồng bộ gì cả, nên bean thread-safe hay không là do mình viết.
>
> Nguyên tắc em theo là service phải stateless: field chỉ chứa dependency và config, để `final`, inject qua constructor. Dữ liệu theo request thì đi bằng tham số và biến local, vì chúng nằm trên stack riêng của từng thread. Nếu thật sự cần state dùng chung, như bộ đếm hay cache, thì em dùng `AtomicLong` hay `ConcurrentHashMap`. Còn context theo request thì dùng `SecurityContextHolder`, bean `@RequestScope`, hoặc `ThreadLocal` có `remove()` trong `finally`.
>
> Em từng xử lý một sự cố khách thấy thông tin của người khác ở trang tài khoản. Nguyên nhân là một PR refactor chuyển biến local thành field trong service, hai request đồng thời ghi đè lên nhau. Lỗi chỉ xảy ra lúc cao điểm và không có exception nào. Em sửa về biến local, viết test bắn 3.000 lượt gọi song song để tái hiện, rồi thêm luật ArchUnit bắt field của `@Service` phải `final` để CI chặn từ đầu."

---

## 6. Câu hỏi đào sâu

**"Vậy đổi `ProfileService` sang `@Scope("prototype")` có giải quyết được không?"**

> Gần như không. Prototype nghĩa là mỗi lần **xin từ container** thì tạo instance mới. Nhưng `ProfileService` được inject vào controller, mà controller là singleton, chỉ được tạo một lần. Nên nó cũng chỉ nhận đúng một instance prototype, và mọi request vẫn dùng chung instance đó.
>
> Muốn mỗi lần dùng có một instance mới thì phải xin lại từ container ở mỗi lần gọi: inject `ObjectProvider<ProfileService>` rồi gọi `getObject()`, hoặc dùng `@Lookup`, hoặc khai báo scoped proxy. Nhưng với bài này thì sửa cho stateless vẫn đơn giản và rẻ hơn nhiều.

**"Còn những kiểu state nào khác hay gây lỗi tương tự?"**

> Có mấy loại em hay gặp. `SimpleDateFormat` hay `DecimalFormat` khai báo làm field để "dùng lại cho đỡ tốn": hai class này không thread-safe, chạy song song sẽ ra ngày sai hoặc văng `NumberFormatException` lung tung. Cách sửa là dùng `DateTimeFormatter`, vì nó immutable. Thứ hai là `HashMap` làm cache tự chế trong service, ghi đồng thời có thể làm hỏng cấu trúc map. Thứ ba là `ThreadLocal` quên `remove()`.
>
> Ngoài ra còn các client có state, như một `StringBuilder` hay một list "lỗi" dùng chung để gom cảnh báo trong lúc xử lý.

**"Singleton của Spring khác gì Singleton pattern?"**

> Singleton pattern (GoF) bảo đảm cả JVM, hoặc chính xác hơn là cả classloader, chỉ có một instance của class, thường bằng constructor `private` và field `static`. Singleton của Spring là **một instance cho mỗi bean definition trong một container**. Cùng một class vẫn có thể khai báo thành 2 bean khác nhau, ví dụ 2 `DataSource`. Class cũng không cần biết mình là singleton, nên vẫn test được bằng cách `new` bình thường. Còn về đa luồng thì cả hai đều không tự thread-safe.

---

## 7. Ghi nhớ nhanh

- Bean mặc định là **singleton**: một instance dùng chung cho **mọi thread**. Spring **không** tự làm nó thread-safe.
- Field = heap, dùng chung. Biến local và tham số = stack, riêng từng thread. **Dữ liệu theo request không bao giờ để trong field.**
- Context theo request: `SecurityContextHolder`, `@RequestScope`, `ThreadLocal` (bắt buộc `remove()` trong `finally`, vì thread được dùng lại).
- Prototype inject vào singleton thì **chỉ tạo 1 lần**. Cần instance mới mỗi lần thì dùng `ObjectProvider`/`@Lookup`.
- Chặn tái phát: test gọi song song + luật ArchUnit "field của `@Service` phải `final`".
