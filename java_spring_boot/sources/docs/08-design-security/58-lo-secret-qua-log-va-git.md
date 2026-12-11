---
title: "Xóa secret key khỏi code rồi, 3 ngày sau đối tác vẫn báo có giao dịch lạ"
number: 58
read_time: 12
frequency: 4
level: Mid
description: "Secret nằm trong lịch sử Git, mật khẩu nằm trong log, hash mật khẩu cũ là SHA-256 không salt. Thứ tự xử lý khi lộ key, đưa secret ra khỏi code, che dữ liệu nhạy cảm khi log, và chuyển hash cũ sang BCrypt mà không bắt người dùng đổi mật khẩu."
tags:
  - security
  - secrets
  - logging
  - spring
---

# Bài 58: Xóa secret key khỏi code rồi, 3 ngày sau đối tác vẫn báo có giao dịch lạ

> **Phần 8: Thiết kế code và bảo mật** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring Security 6, Logback, Git
>
> **Sau bài này bạn trả lời được:** Bạn lưu mật khẩu người dùng thế nào? Quản lý secret (API key, mật khẩu DB) ra sao? Lỡ để lộ key thì xử lý theo thứ tự nào? Làm sao để log không chứa dữ liệu nhạy cảm?

---

## 1. Bối cảnh

23h tối thứ Sáu, cổng thanh toán gọi điện: tài khoản merchant của công ty vừa gọi API chi hộ 14 lần từ một IP ở nước ngoài, mỗi lần vài triệu đồng, về các tài khoản ngân hàng lạ.

Lần ngược lại thì thấy: bốn ngày trước, một bạn dev đưa code lên repo cá nhân **public** để thử GitHub Actions. Trong `application.yml` có dòng:

```yaml
payment:
  secret-key: sk_live_51Hq...   # ✗ "tạm thời", để chạy local cho nhanh
```

Sáng hôm sau, bạn ấy phát hiện và commit thêm *"remove secret"* xóa dòng đó. Cả team nghĩ chuyện đã xong. Nhưng key vẫn nằm nguyên trong lịch sử Git, và chưa ai đổi key.

Sau sự cố, team rà lại toàn bộ hệ thống và tìm thêm hai vấn đề:

**Log chứa mật khẩu.** Tìm chữ `password` trong Kibana ra vài nghìn kết quả:

```
INFO  c.s.user.RegisterController - Register request: RegisterRequest[email=lan.nguyen@example.com, password=Lan@2024, phone=0912345678]
TRACE org.hibernate.orm.jdbc.bind - binding parameter (2:VARCHAR) <- [$2a$10$N9qo8uLOickgx2ZMRZoMye...]
```

Dòng đầu do `log.info("Register request: {}", request)`, mà `toString()` của record in ra **mọi** field. Dòng sau do ai đó bật `org.hibernate.orm.jdbc.bind=TRACE` trên production để debug rồi quên tắt.

**Hash mật khẩu cũ không an toàn.** Khoảng 400.000 tài khoản tạo từ hệ thống cũ (2019) vẫn lưu `password = sha256(password)` dạng hex, không có salt. Bản backup database này đã từng được copy sang môi trường staging, nơi rất nhiều người có quyền đọc.

---

## 2. Vì sao xảy ra: thứ gì đã ra khỏi ứng dụng thì coi như đã công khai

### Git không quên

Commit *"remove secret"* chỉ tạo **một phiên bản mới** không có dòng đó. Mọi commit cũ vẫn còn, ai clone repo cũng có, và chỉ cần một lệnh:

```bash
git log -p --all -S "sk_live_"        # tìm mọi commit từng thêm hoặc xóa chuỗi này
```

Với repo public thì còn tệ hơn: có những bot theo dõi liên tục các commit mới trên GitHub để tìm key, thường chỉ vài phút sau khi push. Repo đã bị fork, bị clone, bị cache ở nhiều nơi. Vì vậy **khi key đã lộ, việc xóa nó khỏi Git không làm nó hết lộ**. Chỉ có đổi key mới làm key cũ vô dụng.

### Log được copy đi khắp nơi

Database có phân quyền, có mã hóa, có audit. Log thì được đẩy sang Elasticsearch, lưu 30–90 ngày, backup sang S3, gửi cho bên giám sát, và gần như mọi dev, ops đều đọc được. Mật khẩu vào log là mật khẩu nằm ở nơi được bảo vệ kém nhất hệ thống.

### SHA-256 nhanh, và đó chính là vấn đề

SHA-256 được thiết kế để **nhanh**: một card đồ họa tính được hàng tỷ hash mỗi giây. Không có salt nên hai người cùng mật khẩu `123456` có cùng hash, kẻ tấn công tra bảng tính sẵn là ra. Với 400.000 hash không salt, phần lớn mật khẩu phổ biến sẽ bị dò ra trong thời gian rất ngắn.

Hàm hash cho mật khẩu phải ngược lại: **chậm có chủ đích** và **có salt riêng cho từng mật khẩu**:

```
SHA-256:  sha256("Lan@2024")                    → hàng tỷ lần/giây, cùng mật khẩu = cùng hash
BCrypt:   $2a$10$N9qo8uLOickgx2ZMRZoMye.IjZAgcfl7p92ldGxad68LJZdL17lhW
            │  │  └─ salt (22 ký tự) + hash, salt ngẫu nhiên mỗi lần
            │  └─ cost = 10 → 2^10 vòng, khoảng vài chục đến 100ms một lần trên CPU server
            └─ thuật toán
```

Quy tắc rút ra: **Mọi thứ đã ra khỏi bộ nhớ của ứng dụng (Git, log, response lỗi, heap dump, backup) phải được coi là có thể bị người khác đọc. Secret không nằm trong code, dữ liệu nhạy cảm không vào log, mật khẩu chỉ lưu bằng hàm hash chậm có salt.**

---

## 3. Cách sửa

### Bước 0: khi key đã lộ, làm theo đúng thứ tự

| Thứ tự | Việc | Vì sao |
|---|---|---|
| 1 | **Thu hồi và đổi key ngay** trên trang quản trị của đối tác | Chỉ bước này làm key cũ vô dụng. Làm trong vài phút, không đợi dọn Git |
| 2 | Cập nhật key mới vào nơi lưu secret, deploy lại | Hệ thống chạy lại với key mới |
| 3 | Xem log sử dụng key cũ phía đối tác | Biết kẻ tấn công đã làm gì, từ khi nào, để xử lý giao dịch và báo cáo |
| 4 | Xóa secret khỏi lịch sử Git (`git filter-repo --replace-text`), force push, báo mọi người clone lại | Tránh người sau tìm thấy, nhưng **không thay thế** bước 1 |
| 5 | Họp rút kinh nghiệm, thêm công cụ chặn (mục dưới) | Không lặp lại |

Trong bối cảnh trên, team đã làm bước 4 (theo kiểu commit xóa) và bỏ qua bước 1. Đó là lý do key vẫn bị dùng ba ngày sau.

### Đưa secret ra khỏi code

Trước:

```yaml
payment:
  secret-key: sk_live_51Hq...
```

Sau:

```yaml
payment:
  base-url: https://api.payment-partner.vn
  secret-key: ${PAYMENT_SECRET_KEY:}       # ✓ giá trị đến từ môi trường, mặc định rỗng
```

```java
@ConfigurationProperties(prefix = "payment")
@Validated
public record PaymentProperties(@NotNull URI baseUrl, @NotBlank String secretKey) {

    @Override
    public String toString() {                    // ✓ record tự sinh toString in cả secret, phải ghi đè
        return "PaymentProperties[baseUrl=" + baseUrl + ", secretKey=***]";
    }
}
```

`${PAYMENT_SECRET_KEY:}` kết hợp `@NotBlank`: thiếu biến môi trường thì app **dừng ngay khi khởi động** với thông báo rõ ràng, thay vì chạy với key rỗng rồi lỗi lúc gọi đối tác.

Giá trị thật lấy từ đâu thì tùy hạ tầng:

| Môi trường | Nơi lưu secret |
|---|---|
| Máy dev | File `application-local.yml` hoặc `.env`, có trong `.gitignore`. Dùng key **sandbox**, không bao giờ dùng key production |
| Kubernetes | `Secret`, mount vào container dưới dạng biến môi trường hoặc file |
| Có secret manager | HashiCorp Vault (`spring.config.import: vault://` với Spring Cloud Vault), AWS Secrets Manager (`spring.config.import: aws-secretsmanager:...` với Spring Cloud AWS) |

Thêm công cụ để chặn từ trước khi push:

- **gitleaks** chạy ở pre-commit hook và trong CI, quét cả lịch sử Git.
- Bật **secret scanning** và **push protection** của GitHub: push có chuỗi giống key của các nhà cung cấp lớn sẽ bị chặn.

### Che dữ liệu nhạy cảm trong log

Ba lớp, từ gần nguồn tới xa nguồn:

**1. Đừng để object chứa dữ liệu nhạy cảm in ra toàn bộ.** Ghi đè `toString()` của record có mật khẩu, token, số thẻ. Hoặc log đúng field cần thiết thay vì cả object:

```java
public record RegisterRequest(@Email String email, @NotBlank String password, String phone) {
    @Override
    public String toString() {
        return "RegisterRequest[email=" + email + ", password=***, phone=***]";
    }
}

log.info("Register request email={}", request.email());        // ✓ tốt hơn nữa: chỉ log thứ cần
```

**2. Body request ghi log (như filter ở bài 14) phải đi qua bộ che dữ liệu:**

```java
public final class SensitiveDataMasker {

    private static final ObjectMapper MAPPER = JsonMapper.builder().build();
    private static final Set<String> SENSITIVE = Set.of(
            "password", "newpassword", "oldpassword", "token", "accesstoken", "refreshtoken",
            "secret", "apikey", "cardnumber", "cvv", "otp");

    private SensitiveDataMasker() {}

    public static String mask(String json) {
        if (json == null || json.isBlank()) return "";
        try {
            JsonNode root = MAPPER.readTree(json);
            maskNode(root);
            return MAPPER.writeValueAsString(root);
        } catch (JsonProcessingException e) {
            return "[body không đọc được, bỏ qua]";       // ✓ không parse được thì KHÔNG log nguyên văn
        }
    }

    private static void maskNode(JsonNode node) {
        if (node instanceof ObjectNode obj) {
            var names = new ArrayList<String>();
            obj.fieldNames().forEachRemaining(names::add);
            for (String name : names) {
                if (SENSITIVE.contains(name.toLowerCase(Locale.ROOT))) obj.put(name, "***");
                else maskNode(obj.get(name));
            }
        } else if (node instanceof ArrayNode arr) {
            arr.forEach(SensitiveDataMasker::maskNode);
        }
    }
}
```

Nhánh `catch` quan trọng hơn vẻ ngoài: filter ở bài 14 chỉ giữ tối đa 2KB body, body dài hơn bị cắt thành JSON không hợp lệ. Nếu lúc đó "log nguyên văn cho chắc" thì mật khẩu lọt qua đúng chỗ đó.

**3. Cấu hình logging cho production:**

```yaml
logging:
  level:
    org.hibernate.SQL: WARN
    org.hibernate.orm.jdbc.bind: INFO     # ✓ TRACE ở đây in giá trị mọi tham số SQL
management:
  endpoints:
    web:
      exposure:
        include: health, info, prometheus  # ✓ không mở env, configprops, heapdump ra ngoài
```

Từ Spring Boot 3.0, `/actuator/env` và `/actuator/configprops` mặc định che hết giá trị (`show-values: never`). Nhưng `/actuator/heapdump` là bản chụp toàn bộ bộ nhớ, trong đó có mọi secret đang dùng, nên đừng mở ra ngoài.

> Có thể thêm lớp lưới cuối bằng `%replace` trong pattern của Logback để thay `"password":"..."` bằng `***`. Cách này chạy regex trên mọi dòng log và dễ sót định dạng lạ, nên chỉ dùng làm lớp bổ sung, không thay cho hai lớp trên.

### Chuyển hash SHA-256 cũ sang BCrypt mà không bắt người dùng đổi mật khẩu

Không thể "giải" SHA-256 ra mật khẩu gốc để hash lại. Có hai bước:

**Bước 1: bọc ngay toàn bộ hash cũ.** Chạy một job lấy từng hash SHA-256 cũ, hash tiếp bằng BCrypt, lưu với tiền tố `{sha256-bcrypt}`. Sau job này, database không còn hash SHA-256 trần nào, kể cả của những người không bao giờ đăng nhập lại.

Chạy xong job này rồi mới deploy encoder mới bên dưới: hash không có tiền tố sẽ làm `DelegatingPasswordEncoder` ném `IllegalArgumentException: There is no PasswordEncoder mapped for the id "null"`.

**Bước 2: nâng cấp dần khi người dùng đăng nhập.** Lúc đăng nhập là lúc duy nhất có mật khẩu gốc trong tay. Spring Security tự hash lại bằng BCrypt thuần và lưu đè.

```java
final class Sha256ThenBcryptPasswordEncoder implements PasswordEncoder {

    private final BCryptPasswordEncoder bcrypt = new BCryptPasswordEncoder();

    @Override
    public String encode(CharSequence legacySha256Hex) {      // chỉ job chuyển đổi gọi: đầu vào là hash cũ
        return bcrypt.encode(legacySha256Hex);
    }

    @Override
    public boolean matches(CharSequence rawPassword, String encoded) {
        return bcrypt.matches(sha256Hex(rawPassword), encoded);
    }

    static String sha256Hex(CharSequence raw) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256")
                    .digest(raw.toString().getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);           // chữ thường, khớp cách hệ thống cũ lưu
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
```

```java
@Bean
PasswordEncoder passwordEncoder() {
    Map<String, PasswordEncoder> encoders = Map.of(
            "bcrypt", new BCryptPasswordEncoder(),                    // cost mặc định 10
            "sha256-bcrypt", new Sha256ThenBcryptPasswordEncoder());  // hash cũ đã bọc
    return new DelegatingPasswordEncoder("bcrypt", encoders);         // mật khẩu mới luôn là {bcrypt}
}
```

```java
@Service
@RequiredArgsConstructor
public class PasswordUpgradeService implements UserDetailsPasswordService {

    private final UserRepository users;

    @Override
    @Transactional
    public UserDetails updatePassword(UserDetails user, String newEncodedPassword) {
        users.updatePasswordHash(user.getUsername(), newEncodedPassword);   // {sha256-bcrypt}... → {bcrypt}...
        return User.withUserDetails(user).password(newEncodedPassword).build();
    }
}
```

Khi `DaoAuthenticationProvider` được Spring tạo từ bean `UserDetailsService` (như ở bài 13), nó tự nhận bean `UserDetailsPasswordService`. Mỗi lần đăng nhập thành công, nếu `upgradeEncoding()` báo hash đang dùng không phải `{bcrypt}`, nó hash lại mật khẩu và gọi `updatePassword`.

Sau một thời gian (ví dụ 6 tháng), những tài khoản còn ở dạng `{sha256-bcrypt}` là tài khoản không hoạt động. Vẫn an toàn vì đã được BCrypt bọc, nhưng có thể yêu cầu đặt lại mật khẩu ở lần đăng nhập tới để dọn hẳn.

---

## 4. Code sau khi sửa

Phần code chính nằm ở mục 3: `PaymentProperties` với `${...:}` + `@NotBlank`, `SensitiveDataMasker`, và bộ ba `DelegatingPasswordEncoder` + `Sha256ThenBcryptPasswordEncoder` + `PasswordUpgradeService`. Thêm job bọc hash cũ, chạy theo lô:

```java
@Component
@RequiredArgsConstructor
@Slf4j
public class LegacyPasswordWrapJob {

    private static final String PREFIX = "{sha256-bcrypt}";
    private final UserRepository users;
    private final Sha256ThenBcryptPasswordEncoder legacyEncoder = new Sha256ThenBcryptPasswordEncoder();

    @Transactional
    public int wrapNextBatch(int size) {
        List<UserAccount> batch = users.findLegacyHashes(PageRequest.of(0, size));   // password_hash NOT LIKE '{%'
        for (UserAccount u : batch) {
            String hex = u.getPasswordHash().toLowerCase(Locale.ROOT);
            u.setPasswordHash(PREFIX + legacyEncoder.encode(hex));
        }
        log.info("Wrapped {} legacy password hashes", batch.size());   // ✓ log số lượng, không log hash
        return batch.size();
    }
}
```

Gọi lặp `wrapNextBatch(500)` cho tới khi trả về 0. Với BCrypt cost 10, mỗi hash mất khoảng vài chục mili giây, 400.000 tài khoản chạy một luồng mất vài giờ. Có thể chia song song theo khoảng ID để nhanh hơn.

### Kiểm chứng: log không chứa mật khẩu, hash được nâng cấp sau khi đăng nhập

```java
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ExtendWith(OutputCaptureExtension.class)
class SensitiveDataTest {

    @Autowired TestRestTemplate rest;
    @Autowired UserRepository users;
    @Autowired LegacyPasswordWrapJob wrapJob;

    @Test
    void dangKy_logKhongChuaMatKhauVaSoDienThoai(CapturedOutput output) {
        rest.postForEntity("/api/auth/register",
                Map.of("email", "lan@test.vn", "password", "Lan@2024-secret", "phone", "0912345678"), Void.class);

        assertThat(output).doesNotContain("Lan@2024-secret").doesNotContain("0912345678");
    }

    @Test
    void masker_bodyBiCat_khongLogNguyenVan() {
        String truncated = "{\"email\":\"a@b.vn\",\"password\":\"Lan@20";
        assertThat(SensitiveDataMasker.mask(truncated)).doesNotContain("Lan@20");
    }

    @Test
    void taiKhoanCu_dangNhapXong_hashDuocNangCapSangBcrypt() {
        // tài khoản cũ: sha256("Old@Pass1") dạng hex, chưa có tiền tố
        users.save(UserAccount.legacy("old@test.vn", Sha256ThenBcryptPasswordEncoder.sha256Hex("Old@Pass1")));
        while (wrapJob.wrapNextBatch(500) > 0) { }

        assertThat(users.findByEmail("old@test.vn").orElseThrow().getPasswordHash()).startsWith("{sha256-bcrypt}");

        var login = rest.postForEntity("/api/auth/login",
                Map.of("email", "old@test.vn", "password", "Old@Pass1"), String.class);

        assertThat(login.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(users.findByEmail("old@test.vn").orElseThrow().getPasswordHash()).startsWith("{bcrypt}");
    }
}
```

Test đầu tiên chặn cả hai nguồn rò rỉ trong bối cảnh: `toString()` của record và body trong filter log. Test thứ hai giữ cho nhánh `catch` của masker không bị ai đó "sửa cho tiện" thành log nguyên văn.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Bạn lưu mật khẩu và quản lý secret trong ứng dụng thế nào?"*

> "Mật khẩu em lưu bằng hàm hash chậm có salt, BCrypt hoặc Argon2, qua `DelegatingPasswordEncoder` của Spring Security để hash có tiền tố thuật toán, sau này đổi thuật toán hay tăng cost không phải bắt người dùng đổi mật khẩu. Không dùng SHA-256 hay MD5, vì chúng được thiết kế để nhanh, card đồ họa thử được hàng tỷ lần mỗi giây.
>
> Secret thì không nằm trong code hay Git. Code chỉ có placeholder, giá trị lấy từ biến môi trường, Kubernetes Secret hoặc Vault, kèm `@Validated` để thiếu secret thì app dừng ngay khi khởi động. Ở CI có gitleaks quét. Còn log thì em coi là nơi kém an toàn nhất hệ thống: không log cả object request, ghi đè `toString` của record có dữ liệu nhạy cảm, body log qua bộ che field, và không bật TRACE của Hibernate trên production.
>
> Ở dự án trước, một secret key thanh toán bị đẩy lên repo public. Team commit xóa đi nhưng không đổi key, nên ba ngày sau key vẫn bị dùng để gọi API chi hộ. Bài học em rút ra là khi lộ key thì việc đầu tiên là thu hồi và đổi key, dọn Git là việc sau. Đợt rà soát sau đó còn tìm thấy mật khẩu trong log và 400.000 hash SHA-256 không salt. Em bọc toàn bộ hash cũ bằng BCrypt trong một job, rồi để Spring Security tự nâng cấp sang BCrypt thuần khi người dùng đăng nhập."

---

## 6. Câu hỏi đào sâu

**"BCrypt hay Argon2? Sao không dùng SHA-256 có thêm salt?"**

> SHA-256 thêm salt thì hết bị tra bảng tính sẵn, nhưng vẫn **nhanh**, nên dò từng mật khẩu vẫn rẻ. BCrypt và Argon2 đều chậm có chủ đích và chỉnh được độ chậm. Argon2id còn tốn bộ nhớ, nên dò bằng card đồ họa khó hơn, và là lựa chọn được OWASP ưu tiên hiện nay. Trong Spring, `Argon2PasswordEncoder` cần thêm thư viện BouncyCastle. BCrypt có sẵn, đủ tốt cho phần lớn hệ thống, nhưng chỉ dùng 72 byte đầu của mật khẩu, nên cần giới hạn độ dài ở validation. Các bản Spring Security gần đây đã báo lỗi khi mật khẩu dài quá giới hạn này. Dù chọn cái nào, dùng `DelegatingPasswordEncoder` để sau này đổi được.

**"Đổi secret key định kỳ thế nào để không bị gián đoạn?"**

> Cần một khoảng thời gian **cả key cũ và key mới cùng hợp lệ**. Với key mình dùng để gọi đối tác: tạo key mới trên trang đối tác, cập nhật vào secret store, deploy lần lượt các instance, rồi mới thu hồi key cũ. Với secret mình dùng để kiểm tra chữ ký webhook đối tác gửi tới: cấu hình nhận một **danh sách** secret, chữ ký khớp với bất kỳ secret nào trong danh sách là hợp lệ. Thêm secret mới, chờ đối tác chuyển sang ký bằng secret mới, rồi bỏ secret cũ khỏi danh sách. Secret manager như Vault hay AWS Secrets Manager có sẵn cơ chế xoay vòng theo lịch.

**"Để secret trong biến môi trường có thật sự an toàn không?"**

> An toàn hơn nhiều so với để trong code, nhưng không tuyệt đối. Biến môi trường có thể lộ qua `docker inspect`, qua `/proc/<pid>/environ` nếu có quyền trên máy, qua process con được kế thừa, hoặc qua các công cụ in toàn bộ environment khi app crash. Cách chặt hơn là mount secret dưới dạng file chỉ app đọc được, hoặc lấy trực tiếp từ Vault lúc khởi động. Vault còn sinh được **thông tin đăng nhập database động**, mỗi instance một user có thời hạn, lộ ra cũng tự hết hạn. Chọn cách nào tùy mức rủi ro của hệ thống, nhưng điểm chung là secret không nằm trong Git và đổi được mà không phải sửa code.

---

## 7. Ghi nhớ nhanh

- Thứ gì ra khỏi bộ nhớ ứng dụng (**Git, log, backup, heap dump**) đều coi như có thể bị đọc. Commit xóa secret **không** xóa nó khỏi lịch sử.
- Lộ key: **đổi key trước**, xem log sử dụng, rồi mới dọn Git (`git filter-repo`). Chặn từ đầu bằng gitleaks và push protection.
- Secret: `${ENV:}` + `@NotBlank` để thiếu là dừng khi khởi động, giá trị lấy từ env, Kubernetes Secret hoặc Vault. Ghi đè `toString()` của record chứa secret.
- Log: không log cả object, che field nhạy cảm, **không parse được thì không log nguyên văn**, tắt TRACE `org.hibernate.orm.jdbc.bind`, không mở `heapdump`.
- Mật khẩu: **BCrypt/Argon2** qua `DelegatingPasswordEncoder`. Hash cũ: bọc ngay bằng BCrypt, rồi nâng cấp khi đăng nhập qua `UserDetailsPasswordService`.
