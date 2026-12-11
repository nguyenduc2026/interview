---
title: "Thêm một thư viện dùng chung, service không có database đòi cấu hình DataSource"
number: 16
read_time: 11
frequency: 4
level: Mid
description: "Spring Boot \"tự biết\" tạo DataSource nhờ auto-configuration và các `@Conditional`. Cách đọc condition report để biết vì sao một bean được tạo hay không, cách ghi đè cho đúng, và tự viết một starter nhỏ cho thư viện nội bộ."
tags:
  - spring
  - auto-configuration
---

# Bài 16: Thêm một thư viện dùng chung, service không có database đòi cấu hình DataSource

> **Phần 2: Spring Boot** · Thời gian đọc: ~11 phút · Stack: Java 21, Spring Boot 3.2+, Maven
>
> **Sau bài này bạn trả lời được:** Spring Boot auto-configuration hoạt động thế nào? `@ConditionalOnClass`, `@ConditionalOnMissingBean` dùng để làm gì? Viết một starter riêng ra sao?

---

## 1. Bối cảnh

`notification-service` chỉ gửi email và push, không có database. Sáng thứ Hai, nó build lại với bản mới của thư viện nội bộ `shop-common` và không khởi động được nữa:

```
***************************
APPLICATION FAILED TO START
***************************

Description:

Failed to configure a DataSource: 'url' attribute is not specified and no embedded datasource could be configured.

Reason: Failed to determine a suitable driver class


Action:

Consider the following:
	If you want an embedded database (H2, HSQL or Derby), please put it on the classpath.
	If you have database settings to be loaded from a particular profile you may need to activate it (no profiles are currently active).
```

Code của `notification-service` không đổi dòng nào. Xem lịch sử `shop-common` thì thấy tuần trước có người thêm một class `BaseEntity` dùng chung, kèm dependency:

```xml
<!-- shop-common/pom.xml -->
<dependency>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-data-jpa</artifactId>
</dependency>
```

Một bạn sửa nhanh bằng cách tắt hẳn phần tự cấu hình database:

```java
@SpringBootApplication(exclude = { DataSourceAutoConfiguration.class, HibernateJpaAutoConfiguration.class })
public class NotificationApplication { ... }
```

App chạy lại được. Nhưng trong buổi review, câu hỏi được đặt ra: *"Sao thêm một dependency mà Spring Boot lại đi tạo DataSource? Nó dựa vào đâu để quyết định?"*

---

## 2. Vì sao xảy ra: auto-configuration là một loạt câu "nếu... thì..."

### `@SpringBootApplication` gồm 3 thứ

```java
@SpringBootConfiguration      // = @Configuration
@EnableAutoConfiguration      // ← bật auto-configuration
@ComponentScan                // quét bean trong package của bạn
public @interface SpringBootApplication { }
```

`@EnableAutoConfiguration` đọc file `META-INF/spring/org.springframework.boot.autoconfigure.AutoConfiguration.imports` trong **mọi jar** trên classpath. File trong `spring-boot-autoconfigure.jar` liệt kê khoảng 150 class auto-configuration: cho DataSource, JPA, Jackson, Redis, Kafka, Security... Mỗi class được bọc trong các **điều kiện**, và chỉ áp dụng khi mọi điều kiện đều đúng.

### `DataSourceAutoConfiguration` quyết định thế nào

Rút gọn từ mã nguồn của Spring Boot 3:

```java
@AutoConfiguration(before = SqlInitializationAutoConfiguration.class)
@ConditionalOnClass({ DataSource.class, EmbeddedDatabaseType.class })      // ① có JDBC trên classpath?
@EnableConfigurationProperties(DataSourceProperties.class)                  // đọc spring.datasource.*
public class DataSourceAutoConfiguration {

    @Configuration(proxyBeanMethods = false)
    @Conditional(PooledDataSourceCondition.class)
    @ConditionalOnMissingBean({ DataSource.class, XADataSource.class })    // ② bạn chưa tự khai báo DataSource?
    @Import({ DataSourceConfiguration.Hikari.class, DataSourceConfiguration.Tomcat.class, ... })
    protected static class PooledDataSourceConfiguration { }
}

// DataSourceConfiguration.Hikari, rút gọn
@ConditionalOnClass(HikariDataSource.class)                                // ③ có HikariCP?
@ConditionalOnProperty(name = "spring.datasource.type",
        havingValue = "com.zaxxer.hikari.HikariDataSource", matchIfMissing = true)
static class Hikari {
    @Bean
    @ConfigurationProperties(prefix = "spring.datasource.hikari")
    HikariDataSource dataSource(DataSourceProperties properties, ...) { ... }   // ④ tạo từ spring.datasource.url...
}
```

Áp vào bối cảnh:

```
shop-common kéo theo spring-boot-starter-data-jpa
  → kéo theo spring-jdbc, HikariCP, Hibernate
  ① DataSource.class có trên classpath           ✓
  ② notification-service không tự khai báo DataSource  ✓
  ③ HikariDataSource có trên classpath           ✓
  ④ tạo HikariDataSource từ spring.datasource.url → KHÔNG có url, KHÔNG có H2 → lỗi khởi động
```

Spring Boot không "biết" bạn cần database. Nó chỉ thấy **thư viện JDBC có mặt trên classpath** và suy ra bạn muốn dùng. Classpath là tín hiệu chính của auto-configuration.

### Vì sao bean của bạn được ưu tiên

Auto-configuration được xử lý **sau** các class `@Configuration` của bạn (`AutoConfigurationImportSelector` là một `DeferredImportSelector`). Vì vậy, khi đến lượt kiểm tra `@ConditionalOnMissingBean(DataSource.class)`, Spring đã biết bạn có tự khai báo `DataSource` hay chưa. Đã khai báo thì auto-configuration **lùi lại**, không tạo nữa. Phần lớn bean trong auto-configuration của Boot đều có điều kiện này, nhưng không phải tất cả, nên khi nghi ngờ thì xem condition report (mục 4).

Các điều kiện hay gặp:

| Annotation | Áp dụng khi |
|---|---|
| `@ConditionalOnClass` / `@ConditionalOnMissingClass` | Có / không có class trên classpath |
| `@ConditionalOnBean` / `@ConditionalOnMissingBean` | Đã có / chưa có bean kiểu đó trong context |
| `@ConditionalOnProperty` | Property có giá trị nhất định (hoặc không khai báo, với `matchIfMissing = true`) |
| `@ConditionalOnWebApplication` | Là ứng dụng web (servlet hoặc reactive) |
| `@ConditionalOnResource` | Có file tài nguyên nhất định |

Quy tắc rút ra: **auto-configuration nghĩa là: nếu classpath có thư viện X, và bạn chưa tự khai báo bean Y, thì Spring Boot tạo Y với cấu hình mặc định lấy từ properties. Muốn đổi thì chỉnh property, dùng customizer, hoặc khai báo bean của riêng bạn. Đừng tắt cả khối khi chưa hiểu vì sao nó được bật.**

---

## 3. Cách sửa và cách tùy biến

### Sửa gốc: đừng để thư viện kéo theo thứ người dùng không cần

`exclude` trong bối cảnh chỉ là băng dán: `notification-service` vẫn mang theo Hibernate, HikariCP, hơn 10MB jar không dùng tới, và service tiếp theo dùng `shop-common` sẽ lại gặp đúng lỗi này. Sửa ở thư viện:

- **Tách module**: `shop-common-core` (tiện ích chung, không phụ thuộc gì nặng) và `shop-common-jpa` (`BaseEntity`, phụ thuộc JPA). Service nào có database mới thêm `shop-common-jpa`.
- Hoặc khai báo dependency là **optional** trong thư viện: thư viện vẫn compile được, nhưng dependency không truyền sang service dùng thư viện. Chính `spring-boot-autoconfigure` cũng làm vậy, nên nó không kéo theo Kafka, Redis, Mongo vào dự án của bạn.

```xml
<dependency>
    <groupId>org.springframework.boot</groupId>
    <artifactId>spring-boot-starter-data-jpa</artifactId>
    <optional>true</optional>
</dependency>
```

Muốn biết một dependency từ đâu tới thì chạy `mvn dependency:tree -Dincludes=com.zaxxer:HikariCP`.

### Bốn cách thay đổi hành vi của auto-configuration

Theo thứ tự nên thử:

**1. Chỉnh property** (đủ cho phần lớn trường hợp):

```yaml
spring:
  datasource:
    hikari:
      maximum-pool-size: 20
  jackson:
    default-property-inclusion: non_null
```

**2. Dùng customizer** để chỉnh thêm mà vẫn giữ mọi cấu hình mặc định của Boot:

```java
@Bean
Jackson2ObjectMapperBuilderCustomizer moneyAsString() {
    return builder -> builder.featuresToEnable(JsonGenerator.Feature.WRITE_BIGDECIMAL_AS_PLAIN);
}

@Bean
RestClientCustomizer defaultTimeouts() { ... }
```

**3. Khai báo bean của bạn**, để auto-configuration lùi lại:

```java
@Bean
@Primary
@ConfigurationProperties("app.datasource.main")
DataSource mainDataSource() { return DataSourceBuilder.create().type(HikariDataSource.class).build(); }
```

> Cẩn thận khi tự khai báo bean thay cho auto-configuration: bạn thay **cả** bean, nên mất luôn mọi cấu hình Boot đã làm cho nó. Ví dụ tự khai báo `ObjectMapper` bằng `new ObjectMapper()` thì mất module `JavaTimeModule` cho `LocalDate`, mất cấu hình bỏ qua field lạ, và các property `spring.jackson.*` hết tác dụng. Cần chỉnh một phần thì dùng customizer.

**4. Loại bỏ hẳn** một auto-configuration bằng `spring.autoconfigure.exclude` hoặc thuộc tính `exclude`. Dùng khi chắc chắn không cần, ví dụ service có thư viện Redis trên classpath chỉ để dùng một class tiện ích.

### Viết một starter cho thư viện nội bộ

Công ty có client gọi API đối tác (bài 25) mà 6 service đều dùng, và service nào cũng chép lại một đoạn cấu hình `RestClient` với timeout, header, retry. Đóng gói thành starter: thêm dependency là có bean `PartnerClient` cấu hình sẵn, chỉ cần khai báo `shop.partner.base-url`.

Cấu trúc theo quy ước của Spring Boot, gồm 2 module:

```
shop-partner-client-spring-boot-autoconfigure/      ← chứa code auto-configuration
  src/main/java/com/shop/partner/autoconfigure/
      PartnerClientAutoConfiguration.java
      PartnerClientProperties.java
  src/main/resources/META-INF/spring/
      org.springframework.boot.autoconfigure.AutoConfiguration.imports

shop-partner-client-spring-boot-starter/            ← không có code, chỉ gom dependency
  pom.xml: autoconfigure + partner-client + spring-boot-starter
```

Tên starter của bên thứ ba đặt theo dạng `xxx-spring-boot-starter`. Tiền tố `spring-boot-starter-xxx` dành riêng cho các starter chính thức của Spring Boot.

Mấy quy tắc khi viết auto-configuration:

- Dùng `@AutoConfiguration`, **không** dùng `@ComponentScan` trong thư viện. Quét package trong thư viện có thể kéo bean vào mọi service mà không ai kiểm soát được.
- Mọi bean đều có `@ConditionalOnMissingBean`, để service dùng starter vẫn tự thay được.
- Có công tắc tắt: `@ConditionalOnProperty(prefix = "shop.partner", name = "enabled", matchIfMissing = true)`.
- Cần chạy sau auto-configuration khác thì khai báo `@AutoConfiguration(after = ...)`.
- Thêm `spring-boot-configuration-processor` để sinh metadata, IDE sẽ gợi ý `shop.partner.*` khi gõ `application.yml`.

---

## 4. Code sau khi sửa

```java
@ConfigurationProperties(prefix = "shop.partner")
@Validated
public record PartnerClientProperties(
        @NotNull URI baseUrl,
        @DefaultValue("1s") Duration connectTimeout,
        @DefaultValue("2s") Duration readTimeout,
        String apiKey) {}
```

```java
@AutoConfiguration(after = RestClientAutoConfiguration.class)
@ConditionalOnClass(PartnerClient.class)
@ConditionalOnProperty(prefix = "shop.partner", name = "enabled", havingValue = "true", matchIfMissing = true)
@EnableConfigurationProperties(PartnerClientProperties.class)
public class PartnerClientAutoConfiguration {

    @Bean
    @ConditionalOnMissingBean
    PartnerClient partnerClient(ObjectProvider<RestClient.Builder> builderProvider, PartnerClientProperties props) {
        var httpClient = HttpClient.newBuilder().connectTimeout(props.connectTimeout()).build();
        var factory = new JdkClientHttpRequestFactory(httpClient);
        factory.setReadTimeout(props.readTimeout());

        RestClient restClient = builderProvider.getIfAvailable(RestClient::builder)   // dùng builder của Boot nếu có
                .baseUrl(props.baseUrl().toString())
                .requestFactory(factory)
                .defaultHeaders(h -> {
                    if (props.apiKey() != null) h.set("X-Api-Key", props.apiKey());
                })
                .build();
        return new PartnerClient(restClient);
    }
}
```

```
# src/main/resources/META-INF/spring/org.springframework.boot.autoconfigure.AutoConfiguration.imports
com.shop.partner.autoconfigure.PartnerClientAutoConfiguration
```

Service dùng starter chỉ cần:

```xml
<dependency>
    <groupId>com.shop</groupId>
    <artifactId>shop-partner-client-spring-boot-starter</artifactId>
</dependency>
```

```yaml
shop:
  partner:
    base-url: https://api.partner.vn
    api-key: ${PARTNER_API_KEY}
```

### Kiểm chứng: đọc condition report, và test auto-configuration bằng `ApplicationContextRunner`

Khi app không khởi động được, Spring Boot gợi ý ngay trong log: *"To display the condition evaluation report re-run your application with 'debug' enabled."* Chạy với `--debug` (hoặc `debug: true`) sẽ in ra vì sao từng auto-configuration được áp dụng hay không. Trích một phần của `notification-service` lúc lỗi:

```
============================
CONDITIONS EVALUATION REPORT
============================

Positive matches:
-----------------

   DataSourceAutoConfiguration matched:
      - @ConditionalOnClass found required classes 'javax.sql.DataSource', 'org.springframework.jdbc.datasource.embedded.EmbeddedDatabaseType' (OnClassCondition)

   DataSourceConfiguration.Hikari matched:
      - @ConditionalOnClass found required class 'com.zaxxer.hikari.HikariDataSource' (OnClassCondition)
      - @ConditionalOnProperty (spring.datasource.type=com.zaxxer.hikari.HikariDataSource) matched (OnPropertyCondition)
      - @ConditionalOnMissingBean (types: javax.sql.DataSource; SearchStrategy: all) did not find any beans (OnBeanCondition)

Negative matches:
-----------------

   MongoAutoConfiguration:
      Did not match:
         - @ConditionalOnClass did not find required class 'com.mongodb.client.MongoClient' (OnClassCondition)
```

Đọc là thấy ngay: `DataSource` được tạo vì `HikariDataSource` có trên classpath. Trên môi trường đang chạy, xem được thông tin tương tự qua `/actuator/conditions`.

Test auto-configuration của starter không cần khởi động cả ứng dụng. `ApplicationContextRunner` dựng một context nhỏ, mỗi test một bộ điều kiện:

```java
class PartnerClientAutoConfigurationTest {

    private final ApplicationContextRunner runner = new ApplicationContextRunner()
            .withConfiguration(AutoConfigurations.of(PartnerClientAutoConfiguration.class));

    @Test
    void coBaseUrl_thiTaoPartnerClient() {
        runner.withPropertyValues("shop.partner.base-url=https://api.partner.vn")
                .run(ctx -> assertThat(ctx).hasSingleBean(PartnerClient.class));
    }

    @Test
    void enabledFalse_thiKhongTao() {
        runner.withPropertyValues("shop.partner.enabled=false")
                .run(ctx -> assertThat(ctx).doesNotHaveBean(PartnerClient.class));
    }

    @Test
    void serviceTuKhaiBao_thiAutoConfigLuiLai() {
        runner.withPropertyValues("shop.partner.base-url=https://api.partner.vn")
                .withUserConfiguration(CustomPartnerConfig.class)
                .run(ctx -> assertThat(ctx).getBean(PartnerClient.class)
                        .isSameAs(ctx.getBean("customPartnerClient")));
    }

    @Test
    void khongCoThuVienPartnerClient_thiKhongApDung() {
        runner.withClassLoader(new FilteredClassLoader(PartnerClient.class))
                .run(ctx -> assertThat(ctx).doesNotHaveBean(PartnerClientAutoConfiguration.class));
    }

    @Test
    void thieuBaseUrl_thiKhoiDongLoi_voiThongBaoRoRang() {
        runner.run(ctx -> assertThat(ctx).hasFailed()
                .getFailure().rootCause().hasMessageContaining("baseUrl"));
    }

    @Configuration
    static class CustomPartnerConfig {
        @Bean PartnerClient customPartnerClient() { return new PartnerClient(RestClient.create()); }
    }
}
```

`FilteredClassLoader` giả lập việc thư viện không có trên classpath, đúng là tình huống `@ConditionalOnClass` cần kiểm tra. Test cuối cần `spring-boot-starter-validation` (Hibernate Validator) trên classpath thì `@Validated` mới có tác dụng. `RestClient` và `JdkClientHttpRequestFactory.setReadTimeout` có từ Spring 6.1 (Boot 3.2).

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Spring Boot auto-configuration hoạt động thế nào?"*

> "`@SpringBootApplication` bao gồm `@EnableAutoConfiguration`. Annotation này đọc file `AutoConfiguration.imports` trong `META-INF/spring` của mọi jar trên classpath để lấy danh sách các class auto-configuration. Mỗi class được bọc trong các điều kiện: `@ConditionalOnClass` để kiểm tra thư viện có trên classpath, `@ConditionalOnMissingBean` để kiểm tra người dùng chưa tự khai báo bean, `@ConditionalOnProperty` để kiểm tra cấu hình. Đủ điều kiện thì nó tạo bean với giá trị lấy từ properties. Auto-configuration được xử lý sau các `@Configuration` của mình, nên khi mình tự khai báo bean thì phần lớn auto-configuration sẽ lùi lại nhờ `@ConditionalOnMissingBean`.
>
> Ví dụ `DataSourceAutoConfiguration` áp dụng khi có `DataSource` trên classpath, chọn HikariCP nếu có, và tạo DataSource từ `spring.datasource.*` nếu chưa có bean `DataSource` nào. Muốn tùy biến thì em ưu tiên property, sau đó là customizer, rồi mới tự khai báo bean, vì khai báo bean là thay cả bean và mất cấu hình mặc định của Boot.
>
> Ở dự án trước, thư viện dùng chung kéo theo starter JPA, làm một service không có database không khởi động được vì đòi cấu hình DataSource. Em dùng `--debug` để đọc condition report, thấy nguyên nhân là HikariCP có trên classpath, rồi tách thư viện thành module core và module jpa thay vì `exclude` ở từng service. Sau đó em viết thêm một starter cho client gọi API đối tác, test bằng `ApplicationContextRunner`."

---

## 6. Câu hỏi đào sâu

**"`spring.factories` và `AutoConfiguration.imports` khác nhau thế nào?"**

> Trước Spring Boot 2.7, auto-configuration được khai báo trong `META-INF/spring.factories`, với key `org.springframework.boot.autoconfigure.EnableAutoConfiguration`. Từ Boot 2.7, cách mới là file `META-INF/spring/org.springframework.boot.autoconfigure.AutoConfiguration.imports`, mỗi dòng một class, cùng với annotation `@AutoConfiguration`. Từ Boot 3.0, auto-configuration khai báo trong `spring.factories` **không còn được nhận** nữa. Đây là lỗi hay gặp khi nâng cấp: starter nội bộ cũ vẫn compile được, nhưng bean không bao giờ được tạo, và không có lỗi nào báo ra. `spring.factories` vẫn còn dùng cho những thứ khác như `ApplicationListener` hay `EnvironmentPostProcessor`.

**"Dùng `@ConditionalOnMissingBean` trong class `@Configuration` bình thường của mình được không?"**

> Được về cú pháp, nhưng kết quả có thể không như mong đợi. Điều kiện này được kiểm tra **tại thời điểm** Spring đọc tới bean definition đó, và chỉ thấy những bean đã được đăng ký trước đó. Thứ tự giữa các class `@Configuration` thông thường thì không được đảm bảo. Nên nếu bean "thay thế" nằm ở một class được đọc sau, điều kiện vẫn thấy là chưa có bean, và cả hai bean cùng được tạo. Tài liệu của Spring Boot khuyên chỉ dùng các điều kiện dựa trên bean trong class auto-configuration, vì những class này luôn được xử lý sau mọi cấu hình của người dùng.

**"Auto-configuration có làm app khởi động chậm không? 150 class mà?"**

> Ít hơn nhiều so với tưởng tượng. Lúc build, Spring Boot sinh sẵn file metadata (`spring-autoconfigure-metadata.properties`) chứa các điều kiện `@ConditionalOnClass` của từng class auto-configuration. Khi khởi động, nó lọc bằng file này trước, nên phần lớn class không có thư viện tương ứng bị loại mà **không cần nạp class**. Thứ thật sự làm chậm khởi động thường là những gì auto-configuration được kích hoạt và làm: khởi tạo Hibernate, quét entity, kết nối DB. Đây là thêm một lý do để không kéo dependency thừa vào service, như JPA trong bối cảnh của bài này.

---

## 7. Ghi nhớ nhanh

- `@SpringBootApplication` = `@Configuration` + **`@EnableAutoConfiguration`** + `@ComponentScan`. Danh sách auto-configuration nằm trong file **`META-INF/spring/...AutoConfiguration.imports`** (Boot 3 không còn đọc `spring.factories` cho việc này).
- Auto-configuration = **nếu có class trên classpath** (`@ConditionalOnClass`) **và chưa có bean** (`@ConditionalOnMissingBean`) **thì tạo bean** từ properties. Classpath là tín hiệu chính, nên thêm dependency có thể bật thêm cấu hình.
- Tùy biến theo thứ tự: **property → customizer → tự khai báo bean → exclude**. Tự khai báo bean là thay cả bean, mất cấu hình mặc định của Boot.
- Vì sao bean được hay không được tạo: chạy **`--debug`** để xem condition report, hoặc xem **`/actuator/conditions`**. Thư viện dùng chung thì khai báo dependency nặng là **`optional`** hoặc tách module.
- Starter tự viết: module autoconfigure + module starter, `@AutoConfiguration`, **không `@ComponentScan`**, mọi bean có `@ConditionalOnMissingBean`, có công tắc `enabled`, test bằng **`ApplicationContextRunner`**.
