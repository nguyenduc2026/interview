---
title: "Dùng JPA hết rồi mà pentest vẫn tìm ra SQL injection, kèm XSS và CSRF"
number: 56
read_time: 12
frequency: 4
level: Mid
description: "Ba lỗi kinh điển trong một báo cáo pentest: SQL injection qua tham số `sort`, stored XSS ở trang admin, CSRF vì tắt `csrf()` cho cả ứng dụng. Cơ chế của từng lỗi, cách sửa trong Spring và chỗ của chúng trong OWASP Top 10."
tags:
  - security
  - owasp
  - spring
---

# Bài 56: Dùng JPA hết rồi mà pentest vẫn tìm ra SQL injection, kèm XSS và CSRF

> **Phần 8: Thiết kế code và bảo mật** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring Security 6, Thymeleaf, PostgreSQL
>
> **Sau bài này bạn trả lời được:** SQL injection, XSS, CSRF xảy ra thế nào và bạn chặn chúng ra sao trong Spring? Dùng JPA thì còn bị SQL injection không? API dùng JWT có cần bật CSRF không?

---

## 1. Bối cảnh

Trước khi mở bán cho đối tác lớn, công ty thuê một đơn vị pentest kiểm tra hệ thống. Hai tuần sau, báo cáo gửi về:

| # | Mức độ | Lỗi | Vị trí |
|---|---|---|---|
| 1 | High | SQL injection (blind, qua tham số `sort`) | `GET /api/products` |
| 2 | High | Stored XSS | Trang admin duyệt đánh giá sản phẩm |
| 3 | Medium | CSRF | `POST /admin/vouchers` |

Phản ứng đầu tiên của team: *"SQL injection? Cả dự án dùng JPA mà."* Gần như đúng. Chỉ trừ một repository viết bằng `JdbcTemplate` cho ô tìm kiếm sản phẩm, vì cần câu SQL tối ưu riêng:

```java
public List<ProductRow> search(String keyword, String sort, String dir) {
    String sql = "SELECT id, name, price FROM products"
               + " WHERE name ILIKE '%" + keyword + "%'"
               + " ORDER BY " + sort + " " + dir           // ✗ ghép thẳng tham số từ URL
               + " LIMIT 50";
    return jdbc.query(sql, PRODUCT_ROW);
}
```

Pentester gửi `sort` là một biểu thức SQL:

```
GET /api/products?q=ao&dir=asc&sort=(CASE WHEN (SELECT substring(password_hash,1,1) FROM users WHERE email='admin@shop.vn')='$' THEN price ELSE name END)
```

Nếu ký tự đầu tiên của hash mật khẩu admin là `$`, kết quả sắp theo giá, ngược lại sắp theo tên. Mỗi request trả lời đúng một câu hỏi có/không. Chạy tự động vài nghìn request là đọc được từng ký tự của bất kỳ cột nào trong database. Kỹ thuật này gọi là **blind SQL injection**.

Hai lỗi còn lại nằm ở trang admin (Thymeleaf, đăng nhập bằng form và session):

```html
<!-- Trang duyệt đánh giá: dùng utext vì đánh giá cho phép in đậm, in nghiêng -->
<td th:utext="${review.content}"></td>                    <!-- ✗ -->
```

```java
// SecurityConfig: một cấu hình cho cả API lẫn admin, chép từ cấu hình API
http.csrf(csrf -> csrf.disable())                           // ✗
    .formLogin(Customizer.withDefaults())
    ...
```

Pentester để lại một đánh giá sản phẩm chứa `<img src=x onerror="...">`. Khi admin mở trang duyệt, đoạn JavaScript chạy **với quyền của admin**. Còn với CSRF, họ dựng một trang web ở domain khác, có form tự submit tới `/admin/vouchers`. Admin đang đăng nhập mà mở trang đó là tạo ra một voucher giảm 100%.

---

## 2. Vì sao xảy ra: dữ liệu bị hiểu nhầm thành lệnh

Cả ba lỗi có chung một gốc: **hệ thống không phân biệt được đâu là dữ liệu, đâu là lệnh, hay đâu là ý định thật của người dùng**.

```
SQL injection:  "... ORDER BY " + sort
                → PostgreSQL parse cả chuỗi, phần người dùng gửi lên trở thành một phần câu SQL

XSS:            th:utext="${review.content}"
                → trình duyệt parse nội dung đánh giá như HTML, gặp onerror="..." thì chạy JavaScript

CSRF:           <form action="https://admin.shop.vn/admin/vouchers" method="POST"> trên trang lạ
                → trình duyệt tự gắn cookie session của admin.shop.vn vào request,
                  server không phân biệt được admin tự bấm hay trang khác gửi thay
```

### Vì sao JPA hay `PreparedStatement` chặn được SQL injection, nhưng không chặn hết

Với `PreparedStatement`, câu SQL có dấu `?` được gửi cho database parse **trước**, rồi giá trị mới được gắn vào sau. Giá trị chỉ có thể là giá trị, không thể thay đổi cấu trúc câu lệnh. JPA, Spring Data và `NamedParameterJdbcTemplate` đều dùng cơ chế này khi bạn truyền tham số.

Nhưng placeholder chỉ dùng được cho **giá trị**. Tên cột, tên bảng, `ASC`/`DESC` trong `ORDER BY` không thể truyền bằng `?`. Đó chính là chỗ dev hay ghép chuỗi, và cũng là chỗ pentester thử đầu tiên. Ghép chuỗi vào JPQL (`em.createQuery("... where name = '" + name + "'")`) hay native query cũng bị injection y như SQL thường.

### XSS lấy cắp phiên làm việc dù cookie có `HttpOnly`

Cookie `JSESSIONID` mặc định có `HttpOnly` nên JavaScript không đọc được. Nhưng kẻ tấn công không cần đọc cookie: đoạn script chạy ngay trong trang admin, cùng origin, nên nó gọi `fetch('/admin/...')` là trình duyệt tự gắn cookie. Nó cũng đọc được CSRF token có trong trang. **XSS vượt qua mọi lớp chống CSRF**, nên phải sửa cả hai.

### CSRF và `SameSite`

Chrome mặc định coi cookie không khai báo `SameSite` là `Lax`, và `Lax` không gửi cookie theo POST từ site khác (trừ một ngoại lệ khoảng 2 phút ngay sau khi cookie được tạo). Nhưng chỗ dựa này không đủ: Firefox và Safari (tại thời điểm viết) không áp dụng mặc định này, và `SameSite` tính theo *site* chứ không theo *origin*. Một subdomain khác như `blog.shop.vn` có lỗ hổng vẫn được coi là cùng site với `admin.shop.vn`.

Quy tắc rút ra: **Đừng ghép dữ liệu người dùng vào thứ sẽ được thực thi. SQL thì dùng tham số, phần nào không tham số hóa được thì dùng whitelist. HTML thì escape khi xuất. Request thay đổi dữ liệu mà xác thực bằng cookie thì phải có CSRF token.**

---

## 3. Cách sửa từng lỗi

### SQL injection: tham số cho giá trị, whitelist cho phần còn lại

Trước:

```java
" WHERE name ILIKE '%" + keyword + "%' ORDER BY " + sort + " " + dir
```

Sau: `sort` và `dir` không còn là chuỗi tự do mà là enum. Spring tự chuyển tham số URL sang enum, giá trị lạ thì trả 400 trước khi vào tới repository.

```java
public enum ProductSort {
    PRICE("p.price"), NAME("p.name"), NEWEST("p.created_at");

    final String column;
    ProductSort(String column) { this.column = column; }
}
```

```java
@GetMapping("/api/products")
public List<ProductRow> search(@RequestParam String q,
                               @RequestParam(defaultValue = "NEWEST") ProductSort sort,    // ✓ chỉ nhận 3 giá trị
                               @RequestParam(defaultValue = "DESC") Sort.Direction dir) {  // ✓ ASC | DESC
    return repository.search(q, sort, dir);
}
```

```java
public List<ProductRow> search(String keyword, ProductSort sort, Sort.Direction dir) {
    String sql = """
            SELECT p.id, p.name, p.price FROM products p
            WHERE p.name ILIKE :pattern ESCAPE '\\'
            ORDER BY %s %s, p.id
            LIMIT 50
            """.formatted(sort.column, dir.name());          // ✓ chỉ ghép chuỗi lấy từ enum của mình
    var params = Map.of("pattern", "%" + escapeLike(keyword) + "%");   // ✓ giá trị đi qua tham số
    return jdbc.query(sql, params, PRODUCT_ROW);             // NamedParameterJdbcTemplate
}

private static String escapeLike(String s) {
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_");
}
```

`escapeLike` không phải để chống injection (tham số đã lo việc đó). Nó để người dùng gõ `%` không biến thành wildcard khớp mọi dòng.

> Spring Data có sẵn một lớp bảo vệ cho `Sort`: với derived query và `@Query` JPQL, nó chỉ chấp nhận tên thuộc tính hoặc alias hợp lệ. Muốn truyền một biểu thức tùy ý phải gọi `JpaSort.unsafe(...)`, cái tên đã nói lên rủi ro. Vì vậy dùng `Pageable` của Spring Data thường an toàn hơn tự ghép `ORDER BY`. Nhưng đừng truyền thẳng chuỗi từ request vào `JpaSort.unsafe`.

### XSS: escape khi xuất, sanitize khi cho phép HTML, thêm CSP

**1. Mặc định dùng `th:text`.** Thymeleaf escape `<`, `>`, `"`, `&`, nên `<img onerror=...>` hiện ra thành chữ, không chạy được:

```html
<td th:text="${review.content}"></td>     <!-- ✓ -->
```

**2. Nếu thật sự cho phép một số thẻ HTML** (in đậm, in nghiêng), làm sạch nội dung **khi lưu** bằng thư viện có danh sách thẻ được phép, thay vì tự viết regex lọc `<script>`:

```java
// com.googlecode.owasp-java-html-sanitizer:owasp-java-html-sanitizer
private static final PolicyFactory REVIEW_POLICY = Sanitizers.FORMATTING;   // b, i, u, strong, em...

public Review create(Long productId, Long userId, String rawContent) {
    String safe = REVIEW_POLICY.sanitize(rawContent);       // ✓ bỏ mọi thẻ/thuộc tính ngoài danh sách
    return reviews.save(new Review(productId, userId, safe));
}
```

Sau đó trang admin mới được dùng `th:utext`, vì dữ liệu trong DB đã sạch.

**3. Thêm Content-Security-Policy** làm lớp bảo vệ thứ hai. Với `script-src 'self'`, trình duyệt từ chối chạy script inline, kể cả `onerror="..."`, nên nếu còn sót một chỗ chưa escape thì payload cũng không chạy:

```java
http.headers(h -> h.contentSecurityPolicy(csp -> csp.policyDirectives(
        "default-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'none'")));
```

Spring Security đã tự thêm `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` và `Cache-Control`. CSP thì phải tự cấu hình, vì nó phụ thuộc trang của bạn tải script từ đâu.

> Với REST API trả JSON cho frontend React: React escape mặc định, chỉ nguy hiểm khi dùng `dangerouslySetInnerHTML`. Nếu frontend cần hiển thị HTML thì làm sạch ở backend khi lưu (như trên) hoặc dùng DOMPurify ở frontend. Backend vẫn nên làm sạch, vì cùng dữ liệu có thể được hiển thị ở nhiều nơi: app mobile, email, trang admin.

### CSRF: tách cấu hình cho API và cho trang dùng session

Lỗi gốc là **một** `SecurityFilterChain` dùng chung cho hai kiểu xác thực khác nhau. API dùng Bearer token trong header `Authorization`. Trình duyệt không tự gắn header này, nên trang lạ không giả mạo được, và tắt CSRF cho API là hợp lý. Trang admin dùng cookie session, trình duyệt tự gắn, nên bắt buộc phải có CSRF token.

```java
@Bean
@Order(1)
SecurityFilterChain apiChain(HttpSecurity http) throws Exception {
    http.securityMatcher("/api/**")
        .csrf(csrf -> csrf.disable())                         // ✓ chỉ cho API dùng Bearer token
        .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
        .oauth2ResourceServer(o -> o.jwt(Customizer.withDefaults()))
        .authorizeHttpRequests(a -> a.anyRequest().authenticated());
    return http.build();
}

@Bean
@Order(2)
SecurityFilterChain adminChain(HttpSecurity http) throws Exception {
    http.authorizeHttpRequests(a -> a
            .requestMatchers("/login", "/error", "/css/**", "/js/**").permitAll()
            .requestMatchers("/admin/**").hasRole("ADMIN")
            .anyRequest().denyAll())
        .formLogin(f -> f.loginPage("/login"))
        // ✓ CSRF bật mặc định, chỉ cần không tắt
        .headers(h -> h.contentSecurityPolicy(csp -> csp.policyDirectives(
                "default-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'none'")));
    return http.build();
}
```

Trong Thymeleaf, form dùng `th:action` sẽ tự có thêm input ẩn `_csrf`, nên không phải sửa từng form:

```html
<form th:action="@{/admin/vouchers}" method="post"> ... </form>
<!-- render ra: <input type="hidden" name="_csrf" value="..."> -->
```

Thêm `SameSite` cho cookie session làm lớp thứ hai, và **không thay đổi dữ liệu bằng `GET`**: `SameSite=Lax` vẫn gửi cookie khi người dùng bấm link `GET` từ site khác.

```yaml
server:
  servlet:
    session:
      cookie:
        same-site: lax    # strict an toàn hơn, nhưng admin bấm link từ Slack/email sẽ thấy bị đăng xuất
```

### Ba lỗi trong OWASP Top 10

| Lỗi | OWASP Top 10 (2021) | Gốc rễ | Cách chặn chính |
|---|---|---|---|
| SQL injection | A03 Injection | Ghép input vào câu SQL | Tham số cho giá trị, whitelist cho tên cột và chiều sắp xếp |
| XSS | A03 Injection | Xuất input ra HTML không escape | Escape khi xuất, sanitize khi cho phép HTML, CSP |
| CSRF | A01 Broken Access Control | Trình duyệt tự gắn cookie | CSRF token, `SameSite`, không đổi dữ liệu bằng `GET` |

Bản 2021 là bản hay được hỏi nhất. Bản 2025 có sắp xếp lại thứ tự, nhưng các nhóm lỗi này vẫn còn trong danh sách.

---

## 4. Code sau khi sửa

Phần code chính đã nằm ở mục 3: enum `ProductSort` + `NamedParameterJdbcTemplate`, `Sanitizers.FORMATTING` khi lưu đánh giá, và hai `SecurityFilterChain`. Phần quan trọng hơn là **chứng minh** từng lỗi đã được chặn, để lần pentest sau không quay lại.

### Kiểm chứng: viết lại payload của pentester thành test

```java
@SpringBootTest
@AutoConfigureMockMvc
class SecurityRegressionTest {

    @Autowired MockMvc mockMvc;
    @Autowired ReviewService reviewService;

    // ① SQL injection: biểu thức SQL trong sort bị từ chối ngay ở tầng controller
    @Test
    void sortLaBieuThucSql_thiTra400() throws Exception {
        mockMvc.perform(get("/api/products")
                        .param("q", "ao")
                        .param("sort", "(CASE WHEN 1=1 THEN price ELSE name END)")
                        .with(jwt()))
                .andExpect(status().isBadRequest());
    }

    @Test
    void tuKhoaCoDauNhayVaPhanTram_khongLamHongCauSql() throws Exception {
        mockMvc.perform(get("/api/products").param("q", "x' OR '1'='1 %").with(jwt()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$").isEmpty());
    }

    // ② XSS: thẻ và thuộc tính nguy hiểm bị bỏ khi lưu, thẻ định dạng được giữ
    @Test
    void danhGiaCoPayloadXss_duocLamSachKhiLuu() {
        var saved = reviewService.create(1L, 1L, "<b>Good</b><img src=x onerror=alert(1)>");
        assertThat(saved.getContent()).isEqualTo("<b>Good</b>");
    }

    @Test
    void trangAdmin_coHeaderCsp() throws Exception {
        mockMvc.perform(get("/admin/reviews").with(user("admin").roles("ADMIN")))
                .andExpect(header().string("Content-Security-Policy", containsString("script-src 'self'")));
    }

    // ③ CSRF: không có token thì 403, có token thì qua
    @Test
    void taoVoucher_khongCoCsrfToken_thi403() throws Exception {
        mockMvc.perform(post("/admin/vouchers").param("code", "FREE100").param("percent", "100")
                        .with(user("admin").roles("ADMIN")))
                .andExpect(status().isForbidden());
    }

    @Test
    void taoVoucher_coCsrfToken_thiThanhCong() throws Exception {
        mockMvc.perform(post("/admin/vouchers").param("code", "SALE10").param("percent", "10")
                        .with(user("admin").roles("ADMIN"))
                        .with(csrf()))
                .andExpect(status().is3xxRedirection());
    }
}
```

`csrf()`, `user()` và `jwt()` lấy từ `SecurityMockMvcRequestPostProcessors` của `spring-security-test`.

Để bắt lỗi sớm hơn đợt pentest tiếp theo, thêm hai bước vào CI:

- **SAST** (quét mã nguồn): Semgrep hoặc SpotBugs với plugin Find Security Bugs, phát hiện các mẫu như ghép chuỗi vào `jdbc.query(...)` hay `createQuery(...)`.
- **DAST** (quét ứng dụng đang chạy): OWASP ZAP chạy baseline scan trên môi trường staging.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Bạn phòng chống SQL injection, XSS và CSRF thế nào trong ứng dụng Spring?"*

> "Cả ba lỗi đều do hệ thống nhầm dữ liệu của người dùng thành lệnh, nên em chặn ở đúng chỗ dữ liệu được 'thực thi'.
>
> Với SQL injection, em luôn truyền giá trị qua tham số: JPA, Spring Data hoặc `NamedParameterJdbcTemplate`, không ghép chuỗi. Chỗ dễ sót là những phần không tham số hóa được như tên cột trong `ORDER BY` hay chiều sắp xếp. Chỗ đó em dùng enum hoặc whitelist, giá trị lạ trả 400. Với XSS, em escape khi xuất: Thymeleaf dùng `th:text`, React thì tránh `dangerouslySetInnerHTML`. Nếu nghiệp vụ cho phép HTML thì làm sạch khi lưu bằng OWASP Java HTML Sanitizer, và thêm header Content-Security-Policy làm lớp thứ hai. Với CSRF, API dùng Bearer token trong header thì không cần, vì trình duyệt không tự gắn header. Còn phần nào xác thực bằng cookie thì phải bật CSRF token của Spring Security, kèm `SameSite` cho cookie.
>
> Ở dự án trước, đợt pentest tìm ra đủ cả ba: injection qua tham số `sort` trong một repository viết bằng `JdbcTemplate`, XSS ở trang admin vì dùng `th:utext`, và CSRF vì một `SecurityFilterChain` dùng chung cho cả API lẫn trang admin nên CSRF bị tắt hết. Em sửa từng chỗ, tách thành hai filter chain, rồi viết lại payload của pentester thành test hồi quy để lỗi không quay lại."

---

## 6. Câu hỏi đào sâu

**"Dùng JPA, `PreparedStatement` rồi thì còn bị SQL injection không?"**

> Còn, ở những chỗ vẫn ghép chuỗi. Phổ biến nhất là `ORDER BY` động, vì tên cột và `ASC`/`DESC` không truyền được bằng tham số. Sau đó là JPQL hoặc native query tự ghép, tên bảng động (multi-tenant theo schema), và các hàm như `JpaSort.unsafe` nhận chuỗi từ người dùng. Tham số chỉ bảo vệ phần **giá trị**. Phần cấu trúc câu lệnh phải đến từ code của mình, qua whitelist hoặc enum.

**"API dùng JWT có cần bật CSRF không?"**

> Phụ thuộc vào token nằm ở đâu. Token gửi qua header `Authorization` thì không cần, vì trang lạ không có cách nào khiến trình duyệt tự gắn header đó. Nhưng nếu token nằm trong **cookie** thì trình duyệt lại tự gắn, và CSRF quay lại. Ví dụ endpoint refresh ở bài 13 nhận refresh token qua cookie. Ở đó ta dựa vào `SameSite=Strict` và `Path=/api/auth`, và nếu muốn chắc hơn thì kiểm tra thêm header `Origin` hoặc dùng mẫu double-submit cookie. Ngoài ra, trang lạ gửi được request nhưng không đọc được response, vì CORS chặn, nên kẻ tấn công không lấy được access token mới.

**"Nên escape dữ liệu khi lưu vào database hay khi hiển thị?"**

> Mặc định là escape **khi hiển thị**, theo đúng ngữ cảnh: trong HTML escape kiểu HTML, trong thuộc tính escape kiểu thuộc tính, trong JavaScript hay URL thì cách escape lại khác. Lúc lưu, mình chưa biết dữ liệu sẽ được hiển thị ở đâu. Escape sẵn cho HTML rồi đem dùng trong email text, PDF hay app mobile sẽ hiện ra `&lt;` khắp nơi. Ngoại lệ là khi nghiệp vụ cho phép HTML: lúc đó **sanitize khi lưu** bằng danh sách thẻ được phép, để mọi nơi đọc dữ liệu đều nhận được bản sạch.

---

## 7. Ghi nhớ nhanh

- Cả ba lỗi có chung gốc: **dữ liệu người dùng bị hiểu nhầm thành lệnh** (SQL, HTML/JS) hoặc request giả bị hiểu nhầm là ý định thật (CSRF).
- **SQL injection:** tham số cho giá trị, **enum/whitelist** cho tên cột, `ASC`/`DESC`. JPA không cứu được chỗ bạn tự ghép chuỗi.
- **XSS:** escape khi xuất (`th:text`), sanitize khi lưu nếu cho phép HTML, thêm **CSP**. XSS vượt qua cả `HttpOnly` lẫn CSRF token.
- **CSRF:** chỉ cần khi xác thực bằng **cookie**. Tách `SecurityFilterChain`: API Bearer token tắt CSRF, trang session bật CSRF, kèm `SameSite` và không đổi dữ liệu bằng `GET`.
- OWASP 2021: Injection (SQLi, XSS) là **A03**, CSRF thuộc **A01 Broken Access Control**. Viết payload pentest thành test hồi quy, thêm SAST/DAST vào CI.
