---
title: "Đổi mật khẩu xong, kẻ gian vẫn dùng token cũ thêm 7 ngày"
number: 13
read_time: 12
frequency: 5
level: Mid
description: "JWT stateless nên không thu hồi được trước khi hết hạn. Làm đăng nhập đúng cách với Spring Security: access token ngắn hạn qua resource server có sẵn, refresh token lưu ở server, xoay vòng mỗi lần dùng và phát hiện bị đánh cắp."
tags:
  - spring
  - security
  - jwt
---

# Bài 13: Đổi mật khẩu xong, kẻ gian vẫn dùng token cũ thêm 7 ngày

> **Phần 2: Spring Boot** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring Security 6 (OAuth2 Resource Server), PostgreSQL
>
> **Sau bài này bạn trả lời được:** Spring Security xử lý một request thế nào? Thiết kế đăng nhập bằng JWT + refresh token ra sao? Logout và thu hồi token khi dùng JWT thế nào?

---

## 1. Bối cảnh

Ticket từ CSKH:

> "Khách báo tài khoản bị người lạ đặt hàng. Khách đã **đổi mật khẩu** ngay hôm đó, nhưng 2 ngày sau vẫn có thêm 3 đơn được đặt từ một máy lạ."

Xem log thì người lạ dùng một access token được cấp **trước** khi khách đổi mật khẩu. Token đó còn hợp lệ thêm 5 ngày nữa. Code đăng nhập hiện tại:

```java
@PostMapping("/api/auth/login")
public LoginResponse login(@RequestBody LoginRequest req) {
    User user = userRepo.findByEmail(req.email()).orElseThrow(BadCredentialsException::new);
    if (!passwordEncoder.matches(req.password(), user.getPasswordHash())) throw new BadCredentialsException("...");

    String token = Jwts.builder()
            .subject(String.valueOf(user.getId()))
            .claim("roles", user.getRoles())
            .expiration(Date.from(Instant.now().plus(Duration.ofDays(7))))   // "để user khỏi phải đăng nhập lại"
            .signWith(Keys.hmacShaKeyFor(jwtSecret.getBytes()))              // jwt.secret trong application.yml
            .compact();
    return new LoginResponse(token);
}
```

Cùng với một filter tự viết:

```java
@Component
public class JwtFilter extends OncePerRequestFilter {

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
            throws ServletException, IOException {
        String header = req.getHeader("Authorization");
        if (header != null && header.startsWith("Bearer ")) {
            try {
                Claims claims = Jwts.parser().verifyWith(key).build()
                        .parseSignedClaims(header.substring(7)).getPayload();
                var auth = new UsernamePasswordAuthenticationToken(claims.getSubject(), null, toAuthorities(claims));
                SecurityContextHolder.getContext().setAuthentication(auth);
            } catch (Exception e) {
                // token lỗi thì bỏ qua, coi như chưa đăng nhập
            }
        }
        chain.doFilter(req, res);
    }
}
```

Web app lưu token trong `localStorage`. Nút "Đăng xuất" chỉ xóa token khỏi `localStorage`. Đổi mật khẩu thì chỉ cập nhật `password_hash`.

---

## 2. Vì sao xảy ra: JWT không thể bị "thu hồi"

### JWT là stateless

Server không lưu JWT ở đâu cả. Mỗi request, server chỉ kiểm tra 2 điều: **chữ ký** còn đúng không, và **`exp`** đã qua chưa. Đúng cả hai thì tin. Vì vậy:

- Đổi mật khẩu không ảnh hưởng gì tới token đã cấp. Token không biết mật khẩu là gì.
- Đăng xuất bằng cách xóa token ở client chỉ xóa **bản của client**. Ai đã copy được token thì vẫn dùng được.
- Token sống 7 ngày nghĩa là bị lộ thì kẻ gian có 7 ngày.

Đây không phải lỗi của JWT. Đây là cái giá của stateless: không phải tra DB mỗi request, nhưng mất khả năng thu hồi. Muốn có cả hai thì phải chia thành **2 loại token**:

```
Access token (JWT)          sống 10–15 phút, stateless, gửi kèm mọi request
                            → lộ thì thiệt hại tối đa 15 phút
Refresh token (chuỗi ngẫu   sống 30 ngày, LƯU Ở SERVER, chỉ dùng để xin access token mới
nhiên, không phải JWT)      → thu hồi được bất cứ lúc nào: logout, đổi mật khẩu, nghi bị lộ
```

### Spring Security xử lý một request thế nào

Muốn biết nên đặt logic xác thực ở đâu, cần hình dung request đi qua Spring Security:

```
Request
  │
  ▼
Servlet filter chain của Tomcat
  │
  ├─ DelegatingFilterProxy ──► FilterChainProxy ──► chọn SecurityFilterChain khớp với URL
  │                                                   │
  │       SecurityContextHolderFilter                 │  chuẩn bị SecurityContext rỗng
  │       CorsFilter, CsrfFilter, LogoutFilter ...    │
  │       BearerTokenAuthenticationFilter             │  đọc "Authorization: Bearer ...",
  │                                                   │  giải mã + kiểm tra JWT, đặt Authentication
  │       ExceptionTranslationFilter                  │  lỗi xác thực → 401, thiếu quyền → 403
  │       AuthorizationFilter                         │  kiểm tra quy tắc authorizeHttpRequests
  ▼
DispatcherServlet ──► Controller (@AuthenticationPrincipal, @PreAuthorize)
```

Spring Security **đã có sẵn** `BearerTokenAuthenticationFilter` trong module OAuth2 Resource Server. Nó đọc header, kiểm tra chữ ký, hạn dùng, issuer, và trả `401` kèm header `WWW-Authenticate` theo chuẩn khi token lỗi. Filter tự viết ở trên làm lại việc này, nhưng còn **nuốt mọi lỗi**: token giả, token hết hạn đều thành "chưa đăng nhập" mà không có dòng log nào.

Quy tắc rút ra: **access token stateless thì phải sống ngắn. Khả năng thu hồi nằm ở refresh token được lưu phía server. Đừng tự viết filter kiểm tra JWT khi Spring Security đã có sẵn.**

---

## 3. Thiết kế lại

### Access token: JWT ngắn hạn, để Spring Security kiểm tra

- Sống **15 phút**. Claim: `sub` (user id), `roles`, `iss`, `iat`, `exp`, `jti`.
- Ký bằng **RS256** (cặp khóa RSA): server đăng nhập giữ khóa bí mật để ký, các service khác chỉ cần khóa công khai để kiểm tra. Nếu chỉ có một service thì HS256 cũng được, nhưng secret phải dài ít nhất 256 bit và lấy từ biến môi trường hoặc kho secret, không nằm trong `application.yml` trên Git (bài 58).
- Kiểm tra bằng `oauth2ResourceServer().jwt()`, không tự viết filter.

### Refresh token: chuỗi ngẫu nhiên, lưu hash ở server, xoay vòng mỗi lần dùng

- Là chuỗi ngẫu nhiên 256 bit, **không phải JWT**. Server chỉ lưu **hash SHA-256** của nó, để lộ DB cũng không dùng được token.
- **Xoay vòng (rotation)**: mỗi lần dùng refresh token để lấy access token mới thì refresh token cũ bị đánh dấu đã dùng, và server cấp một refresh token mới.
- **Phát hiện dùng lại (reuse detection)**: các refresh token sinh ra từ cùng một lần đăng nhập thuộc cùng một "họ" (`family_id`). Nếu một refresh token **đã dùng rồi** lại được gửi lên, nghĩa là có 2 bên đang giữ nó, và một trong hai là kẻ gian. Server **thu hồi cả họ**, bắt đăng nhập lại.

```
Đăng nhập      → RT1 (họ F)
Refresh bằng RT1 → RT1 đã dùng, cấp RT2
Refresh bằng RT2 → RT2 đã dùng, cấp RT3
Kẻ gian gửi RT2 (đã copy trước đó) → RT2 ĐÃ DÙNG → thu hồi cả họ F
                                      → RT3 của người dùng thật cũng hết hiệu lực → phải đăng nhập lại
```

### Logout, đổi mật khẩu, khóa tài khoản

| Sự kiện | Việc làm |
|---|---|
| Logout | Thu hồi họ refresh token của phiên đó. Access token còn sống tối đa 15 phút |
| Đổi mật khẩu, nghi bị lộ | Thu hồi **mọi** refresh token của user |
| Cần chặn **ngay lập tức** (khóa tài khoản vi phạm) | Thêm danh sách chặn theo `jti` trong Redis, sống đến khi token hết hạn, hoặc thêm claim `ver` so với `token_version` của user. Cả hai đều làm mất tính stateless, nên chỉ dùng khi thật cần |

### Lưu token ở client

- **Web**: access token để trong **bộ nhớ** (biến JavaScript), không để trong `localStorage`, vì bị XSS là đọc được. Refresh token để trong cookie **`HttpOnly; Secure; SameSite=Strict; Path=/api/auth`**: JavaScript không đọc được, và cookie chỉ được gửi tới endpoint refresh.
- **Mobile**: lưu trong Keychain (iOS) hoặc Keystore (Android).

### So sánh các cách làm

| Cách | Ưu điểm | Nhược điểm | Khi nào chọn |
|---|---|---|---|
| Session phía server (cookie `JSESSIONID`, Spring Session + Redis) | Thu hồi ngay, đơn giản, Spring hỗ trợ sẵn | Mỗi request phải tra session store. Khó dùng cho mobile và cho nhiều service | Web truyền thống, một backend |
| JWT sống dài, không refresh (code ban đầu) | Đơn giản nhất | Không thu hồi được. Lộ là mất quyền kiểm soát trong nhiều ngày | Không nên dùng |
| **JWT ngắn + refresh token xoay vòng** | Không tra DB mỗi request, vẫn thu hồi được qua refresh | Phức tạp hơn, phải xử lý refresh ở client | API cho SPA, mobile, nhiều service |
| Authorization server riêng (Keycloak, Spring Authorization Server, Auth0) | Chuẩn OAuth2/OIDC, có SSO, MFA, đăng nhập mạng xã hội | Thêm một hệ thống phải vận hành hoặc trả phí | Nhiều ứng dụng dùng chung đăng nhập, cần SSO |

---

## 4. Code sau khi sửa

```yaml
jwt:
  issuer: https://auth.shop.vn
  public-key: classpath:keys/jwt-public.pem
  private-key: file:/run/secrets/jwt-private.pem     # mount từ secret, không commit lên Git
```

```java
@Configuration
@EnableMethodSecurity
class SecurityConfig {

    @Bean
    SecurityFilterChain api(HttpSecurity http, JwtAuthenticationConverter jwtAuthConverter) throws Exception {
        return http
                .securityMatcher("/api/**")
                .csrf(csrf -> csrf.disable())                                   // API dùng Bearer, không dùng cookie phiên
                .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(auth -> auth
                        .requestMatchers("/api/auth/login", "/api/auth/refresh").permitAll()
                        .requestMatchers("/api/admin/**").hasRole("ADMIN")
                        .anyRequest().authenticated())
                .oauth2ResourceServer(o -> o.jwt(jwt -> jwt.jwtAuthenticationConverter(jwtAuthConverter)))
                .build();
    }

    @Bean
    JwtDecoder jwtDecoder(@Value("${jwt.public-key}") RSAPublicKey publicKey, @Value("${jwt.issuer}") String issuer) {
        NimbusJwtDecoder decoder = NimbusJwtDecoder.withPublicKey(publicKey).build();
        decoder.setJwtValidator(JwtValidators.createDefaultWithIssuer(issuer));   // exp, nbf (lệch giờ 60s) + iss
        return decoder;
    }

    @Bean
    JwtEncoder jwtEncoder(@Value("${jwt.public-key}") RSAPublicKey publicKey,
                          @Value("${jwt.private-key}") RSAPrivateKey privateKey) {
        RSAKey jwk = new RSAKey.Builder(publicKey).privateKey(privateKey).keyID("2026-12").build();
        return new NimbusJwtEncoder(new ImmutableJWKSet<>(new JWKSet(jwk)));
    }

    @Bean
    JwtAuthenticationConverter jwtAuthenticationConverter() {
        var authorities = new JwtGrantedAuthoritiesConverter();
        authorities.setAuthoritiesClaimName("roles");
        authorities.setAuthorityPrefix("ROLE_");                               // "ADMIN" → ROLE_ADMIN cho hasRole()
        var converter = new JwtAuthenticationConverter();
        converter.setJwtGrantedAuthoritiesConverter(authorities);
        return converter;
    }

    @Bean
    AuthenticationManager authenticationManager(AuthenticationConfiguration config) throws Exception {
        return config.getAuthenticationManager();                              // dùng UserDetailsService + PasswordEncoder
    }

    @Bean
    PasswordEncoder passwordEncoder() {
        return PasswordEncoderFactories.createDelegatingPasswordEncoder();      // bcrypt, có tiền tố {bcrypt} (bài 58)
    }
}
```

Spring Security tự đăng ký bộ chuyển đổi, nên `@Value` đọc thẳng được file PEM thành `RSAPublicKey`/`RSAPrivateKey`. Cần dependency `spring-boot-starter-oauth2-resource-server`.

```sql
CREATE TABLE refresh_token (
    id          BIGSERIAL    PRIMARY KEY,
    user_id     BIGINT       NOT NULL,
    family_id   UUID         NOT NULL,
    token_hash  CHAR(64)     NOT NULL UNIQUE,         -- SHA-256 hex, không lưu token gốc
    expires_at  TIMESTAMPTZ  NOT NULL,
    used_at     TIMESTAMPTZ,
    revoked_at  TIMESTAMPTZ,
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX idx_refresh_token_family ON refresh_token (family_id);
CREATE INDEX idx_refresh_token_user ON refresh_token (user_id) WHERE revoked_at IS NULL;
```

```java
@Service
@RequiredArgsConstructor
public class TokenService {

    private static final Duration ACCESS_TTL = Duration.ofMinutes(15);
    private static final Duration REFRESH_TTL = Duration.ofDays(30);

    private final JwtEncoder jwtEncoder;
    private final RefreshTokenRepository refreshRepo;
    private final SecureRandom random = new SecureRandom();
    @Value("${jwt.issuer}") private String issuer;

    @Transactional
    public TokenPair issueForLogin(User user) {
        return issue(user, UUID.randomUUID());                               // họ mới cho mỗi lần đăng nhập
    }

    // Không rollback khi phát hiện dùng lại: việc thu hồi cả họ PHẢI được commit (bài 08)
    @Transactional(noRollbackFor = RefreshTokenReuseException.class)
    public TokenPair refresh(String rawRefreshToken) {
        RefreshToken current = refreshRepo.findByTokenHashForUpdate(sha256(rawRefreshToken))
                .orElseThrow(InvalidRefreshTokenException::new);

        if (current.getRevokedAt() != null) {
            throw new InvalidRefreshTokenException();                          // đã bị thu hồi (logout, đổi mật khẩu...)
        }
        if (current.getUsedAt() != null) {
            refreshRepo.revokeFamily(current.getFamilyId());                   // ✓ đã dùng mà bị gửi lại: nghi bị đánh cắp
            throw new RefreshTokenReuseException(current.getUserId());
        }
        if (current.getExpiresAt().isBefore(Instant.now())) {
            throw new InvalidRefreshTokenException();
        }
        current.markUsed();
        return issue(current.getUser(), current.getFamilyId());               // xoay vòng: RT mới, cùng họ
    }

    @Transactional
    public void logout(String rawRefreshToken) {
        refreshRepo.findByTokenHash(sha256(rawRefreshToken))
                .ifPresent(rt -> refreshRepo.revokeFamily(rt.getFamilyId()));
    }

    @Transactional
    public void revokeAll(long userId) {                                     // gọi khi đổi mật khẩu
        refreshRepo.revokeAllOfUser(userId);
    }

    private TokenPair issue(User user, UUID familyId) {
        Instant now = Instant.now();
        JwtClaimsSet claims = JwtClaimsSet.builder()
                .issuer(issuer)
                .subject(String.valueOf(user.getId()))
                .issuedAt(now)
                .expiresAt(now.plus(ACCESS_TTL))
                .id(UUID.randomUUID().toString())
                .claim("roles", user.getRoleNames())
                .build();
        String accessToken = jwtEncoder.encode(JwtEncoderParameters.from(claims)).getTokenValue();

        byte[] bytes = new byte[32];
        random.nextBytes(bytes);
        String rawRefresh = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        refreshRepo.save(RefreshToken.create(user, familyId, sha256(rawRefresh), now.plus(REFRESH_TTL)));

        return new TokenPair(accessToken, ACCESS_TTL, rawRefresh, REFRESH_TTL);
    }
}
```

`findByTokenHashForUpdate` dùng `@Lock(LockModeType.PESSIMISTIC_WRITE)` để 2 request refresh cùng lúc với cùng một token không cùng đi qua được bước kiểm tra `used_at` (bài 18).

```java
@RestController
@RequestMapping("/api/auth")
@RequiredArgsConstructor
class AuthController {

    private final AuthenticationManager authManager;
    private final TokenService tokens;
    private final UserRepository userRepo;

    @PostMapping("/login")
    ResponseEntity<AccessTokenResponse> login(@RequestBody @Valid LoginRequest req) {
        Authentication auth = authManager.authenticate(
                UsernamePasswordAuthenticationToken.unauthenticated(req.email(), req.password()));
        User user = userRepo.findByEmail(auth.getName()).orElseThrow();
        return withRefreshCookie(tokens.issueForLogin(user));
    }

    @PostMapping("/refresh")
    ResponseEntity<AccessTokenResponse> refresh(@CookieValue("refresh_token") String refreshToken) {
        return withRefreshCookie(tokens.refresh(refreshToken));
    }

    @PostMapping("/logout")
    ResponseEntity<Void> logout(@CookieValue(name = "refresh_token", required = false) String refreshToken) {
        if (refreshToken != null) tokens.logout(refreshToken);
        ResponseCookie clear = ResponseCookie.from("refresh_token", "").path("/api/auth").maxAge(0).build();
        return ResponseEntity.noContent().header(HttpHeaders.SET_COOKIE, clear.toString()).build();
    }

    private ResponseEntity<AccessTokenResponse> withRefreshCookie(TokenPair pair) {
        ResponseCookie cookie = ResponseCookie.from("refresh_token", pair.refreshToken())
                .httpOnly(true).secure(true).sameSite("Strict")
                .path("/api/auth").maxAge(pair.refreshTtl())
                .build();
        return ResponseEntity.ok()
                .header(HttpHeaders.SET_COOKIE, cookie.toString())
                .body(new AccessTokenResponse(pair.accessToken(), pair.accessTtl().toSeconds()));
    }
}
```

Endpoint `/refresh` đọc refresh token từ cookie, nên về lý thuyết có thể bị CSRF. `SameSite=Strict` chặn trình duyệt gửi cookie này từ trang khác. Có thể thêm một lớp nữa: bắt buộc header tự đặt như `X-Requested-With`, vì form HTML của trang khác không đặt được header tùy ý. Bản cho mobile thì nhận refresh token trong body thay vì cookie.

### Kiểm chứng: token hết hạn, refresh bị dùng lại, đổi mật khẩu

```java
@SpringBootTest
@AutoConfigureMockMvc
class AuthFlowTest {

    @Autowired MockMvc mvc;
    @Autowired TokenService tokens;
    @Autowired UserRepository userRepo;

    @Test
    void tokenHetHan_tra401_kemWwwAuthenticate() throws Exception {
        String expired = signTokenExpiredAt(Instant.now().minus(Duration.ofMinutes(5)));

        mvc.perform(get("/api/v1/orders").header("Authorization", "Bearer " + expired))
                .andExpect(status().isUnauthorized())
                .andExpect(header().string("WWW-Authenticate", containsString("error=\"invalid_token\"")));
    }

    @Test
    void refreshTokenBiDungLai_thuHoiCaHo() {
        TokenPair login = tokens.issueForLogin(user());
        TokenPair second = tokens.refresh(login.refreshToken());            // người dùng thật refresh

        assertThatThrownBy(() -> tokens.refresh(login.refreshToken()))      // kẻ gian dùng lại RT cũ
                .isInstanceOf(RefreshTokenReuseException.class);
        assertThatThrownBy(() -> tokens.refresh(second.refreshToken()))     // RT mới cũng đã bị thu hồi
                .isInstanceOf(InvalidRefreshTokenException.class);
    }

    @Test
    void doiMatKhau_refreshTokenCuKhongDungDuoc() { ... }

    @Test
    void userThuong_goiApiAdmin_tra403() throws Exception {
        mvc.perform(get("/api/admin/reports").with(jwt().authorities(new SimpleGrantedAuthority("ROLE_USER"))))
                .andExpect(status().isForbidden());
    }
}
```

`jwt()` là post-processor của `spring-security-test`, giả lập một JWT đã được xác thực mà không cần ký thật.

Bật `logging.level.org.springframework.security: DEBUG` một lần ở môi trường dev. Lúc khởi động, Spring Security in ra danh sách filter của từng `SecurityFilterChain`, và mỗi request in ra request đó khớp với chain nào, bị từ chối ở filter nào. Đây là cách nhanh nhất để hiểu vì sao một request bị `401` hay `403`.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Bạn làm đăng nhập bằng JWT thế nào? Logout và thu hồi token ra sao?"*

> "JWT là stateless: server chỉ kiểm tra chữ ký và hạn dùng, không lưu token, nên không thu hồi được trước khi hết hạn. Vì vậy em dùng 2 loại token. Access token là JWT sống khoảng 15 phút, ký RS256, chứa user id và role. Refresh token là chuỗi ngẫu nhiên sống 30 ngày, server lưu hash của nó trong DB.
>
> Phía Spring Security, em không tự viết filter mà dùng OAuth2 Resource Server: `BearerTokenAuthenticationFilter` kiểm tra chữ ký, `exp`, issuer, và trả `401` đúng chuẩn. Role lấy từ claim qua `JwtAuthenticationConverter`. Session đặt là `STATELESS`.
>
> Refresh token được xoay vòng: mỗi lần dùng thì đánh dấu đã dùng và cấp token mới cùng họ. Nếu một token đã dùng lại được gửi lên, nghĩa là nó bị đánh cắp, em thu hồi cả họ. Logout thì thu hồi họ đó. Đổi mật khẩu thì thu hồi mọi refresh token của user. Access token còn sống tối đa 15 phút. Muốn chặn ngay thì em thêm danh sách chặn theo `jti` trong Redis, chấp nhận mất một phần tính stateless. Trên web, access token để trong bộ nhớ, refresh token để trong cookie `HttpOnly`, `SameSite=Strict`.
>
> Ở dự án trước, access token sống 7 ngày và không có refresh token. Một khách bị lộ token, đổi mật khẩu rồi mà kẻ gian vẫn đặt được hàng 2 ngày sau. Sau khi chuyển sang thiết kế này, đổi mật khẩu sẽ cắt quyền truy cập trong tối đa 15 phút."

---

## 6. Câu hỏi đào sâu

**"Người dùng mở 2 tab, cả 2 cùng refresh một lúc, có bị coi là token bị đánh cắp không?"**

> Có thể có, nếu cả 2 tab gửi cùng một refresh token gần như cùng lúc: request đến sau thấy token đã dùng và thu hồi cả họ, người dùng bị đăng xuất oan. Có 2 cách xử lý. Phía client, cho các tab dùng chung một tiến trình refresh, ví dụ khóa bằng `BroadcastChannel` hoặc Web Locks API, để chỉ một tab refresh rồi chia sẻ token mới. Phía server, cho một **khoảng ân hạn** ngắn, ví dụ 10 giây: token vừa được dùng trong 10 giây gần nhất mà bị gửi lại thì trả lại đúng cặp token vừa cấp, không coi là dùng lại. Khoảng ân hạn làm giảm một chút độ chặt của reuse detection, nên giữ nó thật ngắn.

**"HS256 và RS256 khác nhau thế nào? Khi nào dùng cái nào?"**

> HS256 dùng **một secret chung** cho cả ký lẫn kiểm tra. Service nào kiểm tra được token thì cũng **tạo được** token. Có 5 service cùng kiểm tra token là có 5 chỗ giữ secret có thể tạo token giả.
>
> RS256 dùng cặp khóa: chỉ server đăng nhập giữ khóa bí mật để ký, các service khác chỉ cần khóa công khai để kiểm tra. Lộ khóa công khai không sao. Có nhiều service thì dùng RS256 (hoặc ES256), công bố khóa công khai qua một endpoint JWKS để các service tự tải về, và khi đổi khóa thì dùng `kid` để phân biệt khóa cũ với khóa mới. Một service duy nhất thì HS256 cũng ổn, miễn là secret đủ dài và không nằm trong source code.

**"Thông tin gì được đưa vào JWT, gì thì không?"**

> JWT chỉ được ký, **không được mã hóa**. Ai cầm token cũng decode Base64 ra đọc được toàn bộ payload. Vì vậy không đưa vào số điện thoại, email, địa chỉ hay bất cứ thông tin cá nhân nào. Chỉ đưa những gì cần để phân quyền: user id, role, có thể thêm tenant id.
>
> Cũng đừng đưa vào những thứ hay thay đổi, như danh sách quyền chi tiết hay số dư. Token sống 15 phút thì trong 15 phút đó, server sẽ tin vào dữ liệu cũ. Quyền thay đổi thường xuyên thì nên kiểm tra ở server, dựa trên dữ liệu hiện tại.

---

## 7. Ghi nhớ nhanh

- JWT **stateless**: server chỉ kiểm tra chữ ký + `exp`, **không thu hồi được**. Đổi mật khẩu hay logout không vô hiệu hóa token đã cấp.
- **2 loại token**: access token JWT **ngắn** (10–15 phút), refresh token **ngẫu nhiên, lưu hash ở server**, thu hồi được.
- Refresh token **xoay vòng** mỗi lần dùng. Token đã dùng mà bị gửi lại → **thu hồi cả họ** (nhớ `noRollbackFor`, bài 08).
- Đừng tự viết filter JWT: dùng **`oauth2ResourceServer().jwt()`** (`BearerTokenAuthenticationFilter`), session `STATELESS`, role qua `JwtAuthenticationConverter`.
- Web: access token trong **bộ nhớ**, refresh token trong cookie **`HttpOnly; Secure; SameSite=Strict`**. Không để token trong `localStorage`.
- RS256 khi nhiều service cùng kiểm tra token. JWT chỉ được ký, **không mã hóa**: không đưa thông tin cá nhân vào.
