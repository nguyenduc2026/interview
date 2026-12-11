---
title: "Scale lên 3 instance, job @Scheduled chạy 3 lần và cộng tiền hoa hồng gấp 3"
number: 37
read_time: 12
frequency: 5
level: Mid
description: "`@Scheduled` chạy trên mọi instance. Cách chỉ cho một instance chạy (ShedLock, advisory lock, tách worker), vì sao vẫn phải viết job idempotent, và cách chia việc cho nhiều instance bằng `SKIP LOCKED`."
tags:
  - spring
  - scheduling
  - distributed-lock
  - postgresql
---

# Bài 37: Scale lên 3 instance, job `@Scheduled` chạy 3 lần và cộng tiền hoa hồng gấp 3

> **Phần 7: Bài toán thực tế ở dự án** · Thời gian đọc: ~12 phút · Stack: Java 21, Spring Boot 3.x, Spring Data JPA, PostgreSQL, ShedLock, Kubernetes
>
> **Sau bài này bạn trả lời được:** Chạy nhiều instance thì `@Scheduled` có vấn đề gì? Làm sao để một job chỉ chạy trên một instance? Vì sao có khóa rồi mà job vẫn phải idempotent?

---

## 1. Bối cảnh

Trước đợt sale cuối năm, team tăng `replicas` của service từ 1 lên 3 để chịu tải. Không ai sửa dòng code nào. Sáng hôm sau có 2 việc:

> CSKH: "Khách phàn nàn nhận **3 email** nhắc thanh toán giống hệt nhau, cùng lúc 9h sáng."
>
> Kế toán: "Ví của cộng tác viên được cộng hoa hồng ngày hôm qua **3 lần**. Tổng chi thừa khoảng 86 triệu, một số người đã rút tiền ra."

Job tính hoa hồng viết từ lúc service mới chạy một instance:

```java
@Component
@RequiredArgsConstructor
public class DailyCommissionJob {

    private final CommissionRepository commissionRepo;
    private final WalletService walletService;

    @Scheduled(cron = "0 5 0 * * *", zone = "Asia/Ho_Chi_Minh")    // 00:05 mỗi ngày
    @Transactional
    public void payDailyCommission() {
        LocalDate yesterday = LocalDate.now(VN).minusDays(1);
        for (Commission c : commissionRepo.findByDateAndStatus(yesterday, CommissionStatus.PENDING)) {
            walletService.credit(c.getAffiliateId(), c.getAmount());
            c.markPaid();
        }
    }
}
```

Code có kiểm tra `status = PENDING` hẳn hoi, nên bạn viết job tin rằng *"chạy lại cũng không sao, cái nào trả rồi thì không trả nữa"*. Log của 3 pod cho thấy điều ngược lại:

```
order-service-7c9f-abcde  00:05:00.012  INFO  DailyCommissionJob : start, pending=1.842
order-service-7c9f-fghij  00:05:00.015  INFO  DailyCommissionJob : start, pending=1.842
order-service-7c9f-klmno  00:05:00.019  INFO  DailyCommissionJob : start, pending=1.842
```

Cả 3 pod cùng thấy 1.842 bản ghi `PENDING`, cùng trong một phần trăm giây.

---

## 2. Vì sao xảy ra: `@Scheduled` không biết có instance khác

`@Scheduled` là bộ lập lịch **trong một JVM**. Mỗi instance có một `TaskScheduler` riêng, đọc cùng biểu thức cron, và không hề biết các instance khác tồn tại:

```
00:05:00   Pod A: TaskScheduler ──► payDailyCommission()  ┐
00:05:00   Pod B: TaskScheduler ──► payDailyCommission()  ├─ cả 3 cùng đọc 1.842 bản ghi PENDING
00:05:00   Pod C: TaskScheduler ──► payDailyCommission()  ┘   trước khi ai kịp commit
```

Câu kiểm tra `status = PENDING` không cứu được, vì đây là kiểu **đọc rồi mới ghi**, giống flash sale ở bài 18. Cả 3 transaction cùng đọc khi chưa ai commit, nên cả 3 cùng thấy `PENDING`, cùng cộng tiền, rồi cùng ghi `PAID`. Ghi `PAID` 3 lần thì vẫn chỉ là `PAID`, nhưng cộng tiền 3 lần thì ví tăng 3 lần.

Còn một chỗ dễ bị bỏ qua: khi bạn deploy bản mới với `replicas: 1`, Kubernetes mặc định dùng `RollingUpdate`, tức là bật pod mới **trước** rồi mới tắt pod cũ. Đúng lúc chuyển giao mà rơi vào giờ chạy job thì cũng có 2 instance chạy cùng lúc. Nghĩa là không cần scale lên 3, chỉ một lần deploy cũng đủ gây chạy trùng.

Quy tắc rút ra: **`@Scheduled` chạy trên mọi instance. Job chạy trong môi trường nhiều instance cần 2 lớp bảo vệ: khóa để chỉ một instance chạy, và bản thân job phải idempotent để lỡ chạy trùng cũng không sai.**

Vì sao cần cả 2 lớp? Khóa nào cũng có lúc hỏng: khóa hết hạn trong khi job vẫn đang chạy, một pod bị GC pause lâu, hay ai đó bấm chạy job bằng tay. Khóa giúp **giảm** số lần chạy trùng, còn idempotent giúp chạy trùng **không gây hậu quả**.

---

## 3. Các cách làm

### Cách 1: Chỉ bật scheduler trên một instance

Cách đơn giản nhất: tách job ra một deployment riêng (worker) với 1 replica, hoặc dùng một cờ cấu hình:

```java
@Configuration
@EnableScheduling
@ConditionalOnProperty(name = "app.scheduling.enabled", havingValue = "true")
class SchedulingConfig {}
```

Có 2 nhược điểm. Instance đó chết là không job nào chạy, cho đến khi có pod mới lên. Và như đã nói ở trên, rolling update vẫn có lúc chạy 2 pod. Muốn dùng cách này cho đúng thì deployment worker phải đặt `strategy: type: Recreate`, tắt pod cũ rồi mới bật pod mới.

### Cách 2: ShedLock, khóa qua bảng trong DB (nên dùng mặc định)

ShedLock là thư viện nhỏ, chuyên làm một việc: đảm bảo một job `@Scheduled` chỉ chạy trên **tối đa một** instance tại một thời điểm. Khóa nằm trong database mà các instance dùng chung, nên không cần thêm hạ tầng.

```sql
CREATE TABLE shedlock (
    name       VARCHAR(64)  NOT NULL PRIMARY KEY,
    lock_until TIMESTAMP    NOT NULL,
    locked_at  TIMESTAMP    NOT NULL,
    locked_by  VARCHAR(255) NOT NULL
);
```

```java
@Scheduled(cron = "0 5 0 * * *", zone = "Asia/Ho_Chi_Minh")
@SchedulerLock(name = "daily-commission", lockAtMostFor = "PT30M", lockAtLeastFor = "PT1M")
public void run() { ... }
```

Cơ chế bên dưới chỉ là một câu `UPDATE` có điều kiện:

```sql
UPDATE shedlock
SET lock_until = <now + lockAtMostFor>, locked_at = <now>, locked_by = 'pod-A'
WHERE name = 'daily-commission' AND lock_until <= <now>;
-- 1 dòng bị ảnh hưởng → giành được khóa, chạy job
-- 0 dòng → instance khác đang giữ, BỎ QUA lần chạy này (không xếp hàng chờ)
```

Hai tham số cần hiểu:

- **`lockAtMostFor`**: instance đang giữ khóa mà chết thì khóa tự hết hạn sau khoảng này. Phải đặt **lớn hơn thời gian chạy lâu nhất** của job. Nếu đặt nhỏ hơn, job chạy quá giờ thì instance khác tưởng khóa đã nhả và chạy chồng lên.
- **`lockAtLeastFor`**: giữ khóa tối thiểu một khoảng, kể cả khi job xong sớm. Nếu job chạy 200ms mà đồng hồ các pod lệch nhau 1 giây, thì pod chậm có thể bắt đầu sau khi pod nhanh đã chạy xong và nhả khóa, và job chạy 2 lần. Dùng `.usingDbTime()` (lấy giờ của database) cũng giúp tránh việc đồng hồ các pod lệch nhau.

> ShedLock **không phải** distributed scheduler. Nó không phân việc, không chạy bù lần bị lỡ, không lưu lịch sử. Pod giữ khóa chết giữa chừng thì phần việc còn lại phải chờ lần chạy sau. Đây là lý do job phải được viết để tự bù (mục 4).

### Cách 3: PostgreSQL advisory lock

Không muốn thêm thư viện hay thêm bảng thì PostgreSQL có sẵn khóa theo một con số:

```java
public interface JobLockRepository extends Repository<Commission, Long> {
    @Query(value = "SELECT pg_try_advisory_xact_lock(:key)", nativeQuery = true)
    boolean tryLock(long key);
}

@Scheduled(cron = "0 5 0 * * *", zone = "Asia/Ho_Chi_Minh")
@Transactional
public void run() {
    if (!jobLockRepo.tryLock(DAILY_COMMISSION_LOCK_KEY)) {
        return;                                    // instance khác đang chạy
    }
    ...
}
```

`pg_try_advisory_xact_lock` tự nhả khi transaction kết thúc, và cũng tự nhả nếu connection đứt. Nhược điểm: phải giữ **một transaction và một connection trong suốt thời gian job chạy**. Job chạy 20 phút là giữ connection 20 phút (bài 63). Chỉ hợp với job ngắn.

> Bản `pg_try_advisory_lock` (không có `xact`) khóa theo **session**, phải unlock trên đúng connection đã lock. Với connection pool như HikariCP, rất dễ unlock nhầm connection hoặc trả connection về pool mà vẫn còn giữ khóa. Đừng dùng bản này nếu không thật sự hiểu nó.

### Cách 4: Chia việc thay vì khóa, dùng `FOR UPDATE SKIP LOCKED`

Nếu job gồm nhiều việc nhỏ độc lập (trả hoa hồng cho từng người, gửi từng email), thì không cần một instance làm hết. Mỗi instance nhận một phần, như relay outbox ở bài 34:

```sql
SELECT id FROM commission
WHERE status = 'PENDING'
ORDER BY id
LIMIT 100
FOR UPDATE SKIP LOCKED;   -- bỏ qua các dòng instance khác đang khóa
```

3 instance cùng chạy thì mỗi instance lấy một nhóm khác nhau, không dòng nào bị xử lý 2 lần, và job xong nhanh gấp khoảng 3 lần. Cách này hợp với job lớn. Nhược điểm là mỗi batch giữ transaction trong lúc xử lý, nên mỗi batch phải nhỏ và nhanh.

### Cách 5: Bộ lập lịch có cluster thật sự

Quartz với JDBC JobStore (`org.quartz.jobStore.isClustered = true`), Kubernetes `CronJob` với `concurrencyPolicy: Forbid`, hoặc Spring Batch khi cần chạy lại từ bước bị lỗi. Dùng khi bạn cần những thứ ShedLock không có: chạy bù lần bị lỡ (misfire), lịch lưu trong DB và sửa được lúc runtime, lịch sử từng lần chạy.

### Lớp bảo vệ thứ hai: job idempotent

Dù chọn cách nào ở trên, mỗi đơn vị việc vẫn phải tự chống chạy trùng. Thay "đọc `PENDING` rồi ghi `PAID`" bằng **một câu `UPDATE` có điều kiện**:

```sql
UPDATE commission SET status = 'PAID', paid_at = now()
WHERE id = :id AND status = 'PENDING';
-- 1 dòng: mình là người chuyển trạng thái → được phép cộng tiền
-- 0 dòng: ai đó đã trả rồi → bỏ qua
```

PostgreSQL khóa dòng khi `UPDATE`. Ở mức isolation mặc định `READ COMMITTED`, hai transaction cùng cập nhật một dòng thì transaction sau phải chờ, và sau khi transaction trước commit, nó kiểm tra lại điều kiện `status = 'PENDING'`, thấy không còn đúng nên cập nhật 0 dòng. Thêm một chốt chặn ở bảng giao dịch ví:

```sql
ALTER TABLE wallet_transaction
    ADD CONSTRAINT uq_wallet_tx_reference UNIQUE (reference_type, reference_id);
-- một khoản hoa hồng chỉ sinh ra tối đa một giao dịch cộng tiền
```

### So sánh các cách làm

| Cách làm | Ưu điểm | Nhược điểm | Khi nào chọn |
|---|---|---|---|
| Cờ cấu hình / worker 1 replica | Không thêm thư viện | Instance đó chết thì job ngừng. Rolling update vẫn có lúc chạy 2 pod | Có sẵn deployment worker, đặt `strategy: Recreate` |
| **ShedLock (JDBC)** | Dùng DB có sẵn, gắn một annotation là xong | Bỏ qua lần chạy khi đang bị khóa, không chạy bù, phải chọn `lockAtMostFor` hợp lý | Mặc định cho đa số job `@Scheduled` |
| PostgreSQL advisory lock | Không cần bảng, tự nhả khi connection đứt | Giữ transaction và connection suốt thời gian job chạy. Chỉ có ở PostgreSQL | Job ngắn, không muốn thêm thư viện |
| Redis lock (Redisson) | Nhanh, có sẵn nếu đã dùng Redis | Thêm phụ thuộc vào Redis. Khóa hết hạn khi job còn chạy thì mất an toàn | Các service không dùng chung DB, đã có Redis |
| `FOR UPDATE SKIP LOCKED` | Mọi instance cùng làm, xong nhanh hơn | Mỗi batch giữ transaction, batch phải nhỏ | Job lớn gồm nhiều việc nhỏ độc lập |
| Quartz cluster / K8s CronJob | Chạy bù, lịch sử, sửa lịch lúc runtime | Nặng hơn, thêm cấu hình và vận hành | Nhiều job quan trọng, cần theo dõi từng lần chạy |

---

## 4. Code sau khi sửa

Dự án chọn **ShedLock + job idempotent**, kết hợp với việc tự bù: job xử lý mọi bản ghi `PENDING` **đến hết hôm qua**, chứ không chỉ riêng ngày hôm qua. Một đêm bị lỡ thì đêm sau tự trả bù.

```xml
<dependency>
    <groupId>net.javacrumbs.shedlock</groupId>
    <artifactId>shedlock-spring</artifactId>
    <version>${shedlock.version}</version>
</dependency>
<dependency>
    <groupId>net.javacrumbs.shedlock</groupId>
    <artifactId>shedlock-provider-jdbc-template</artifactId>
    <version>${shedlock.version}</version>
</dependency>
```

```java
@Configuration
@EnableScheduling
@EnableSchedulerLock(defaultLockAtMostFor = "PT30M")
class SchedulingConfig {

    @Bean
    LockProvider lockProvider(DataSource dataSource) {
        return new JdbcTemplateLockProvider(
                JdbcTemplateLockProvider.Configuration.builder()
                        .withJdbcTemplate(new JdbcTemplate(dataSource))
                        .usingDbTime()                     // dùng giờ của PostgreSQL, không dùng giờ của pod
                        .build());
    }
}

@Component
@RequiredArgsConstructor
@Slf4j
public class DailyCommissionJob {

    private static final ZoneId VN = ZoneId.of("Asia/Ho_Chi_Minh");

    private final CommissionRepository commissionRepo;
    private final CommissionPayer payer;

    @Scheduled(cron = "0 5 0 * * *", zone = "Asia/Ho_Chi_Minh")
    @SchedulerLock(name = "daily-commission", lockAtMostFor = "PT30M", lockAtLeastFor = "PT1M")
    public void run() {
        LockAssert.assertLocked();                         // gọi trực tiếp, không qua proxy → ném lỗi ngay
        LocalDate upTo = LocalDate.now(VN).minusDays(1);
        List<Long> ids = commissionRepo.findIdsByStatusAndDateLessThanEqual(CommissionStatus.PENDING, upTo);

        int paid = 0;
        for (Long id : ids) {
            if (payer.payOne(id)) paid++;
        }
        log.info("daily-commission upTo={} pending={} paid={}", upTo, ids.size(), paid);
    }
}

@Service
@RequiredArgsConstructor
class CommissionPayer {

    private final CommissionRepository commissionRepo;
    private final WalletService walletService;

    @Transactional                                         // mỗi khoản hoa hồng một transaction ngắn
    public boolean payOne(Long commissionId) {
        if (commissionRepo.markPaidIfPending(commissionId) == 0) {
            return false;                                  // ✓ đã được trả (chạy trùng, chạy tay...)
        }
        Commission c = commissionRepo.findById(commissionId).orElseThrow();
        walletService.credit(c.getAffiliateId(), c.getAmount(), "COMMISSION", commissionId);
        return true;
    }
}

public interface CommissionRepository extends JpaRepository<Commission, Long> {

    @Query("select c.id from Commission c where c.status = :status and c.date <= :upTo order by c.id")
    List<Long> findIdsByStatusAndDateLessThanEqual(CommissionStatus status, LocalDate upTo);

    @Modifying
    @Query("""
            update Commission c
            set c.status = com.shop.commission.CommissionStatus.PAID, c.paidAt = CURRENT_TIMESTAMP
            where c.id = :id and c.status = com.shop.commission.CommissionStatus.PENDING
            """)
    int markPaidIfPending(Long id);
}
```

Một vài điểm:

- `payOne` nằm ở **bean khác** để `@Transactional` đi qua proxy (bài 08). Mỗi khoản một transaction ngắn, nên lỗi ở một người không làm rollback cả 1.842 người, và không giữ connection quá lâu.
- `@SchedulerLock` cũng hoạt động qua proxy, nên có đủ các giới hạn của bài 08. `LockAssert.assertLocked()` giúp phát hiện sớm khi method bị gọi mà không qua ShedLock, ví dụ bị gọi nội bộ trong cùng class.
- Hằng enum trong JPQL phải viết đủ tên package (`com.shop.commission.CommissionStatus.PAID`). Ngại dài thì truyền enum vào qua tham số.

### Kiểm chứng: chạy 3 instance thật, và bắn song song vào cùng một bản ghi

Bật log của ShedLock rồi chạy 3 instance bằng `docker compose up --scale app=3`, đặt cron chạy mỗi phút để thử:

```yaml
logging:
  level:
    net.javacrumbs.shedlock: DEBUG
```

```
app-1  00:05:00.031  DEBUG DefaultLockingTaskExecutor : Locked 'daily-commission', lock will be held at most until 2026-12-11T17:35:00.021Z
app-2  00:05:00.034  DEBUG DefaultLockingTaskExecutor : Not executing 'daily-commission'. It's locked.
app-3  00:05:00.036  DEBUG DefaultLockingTaskExecutor : Not executing 'daily-commission'. It's locked.
app-1  00:05:41.870  INFO  DailyCommissionJob         : daily-commission upTo=2026-12-11 pending=1842 paid=1842
```

Còn lớp idempotent thì test bằng cách gọi `payOne` cho cùng một bản ghi từ nhiều thread cùng lúc:

```java
@SpringBootTest
class CommissionPayerConcurrencyTest {

    @Autowired CommissionPayer payer;
    @Autowired WalletRepository walletRepo;

    @Test
    void goiSongSong10Lan_chiCongTienMotLan() throws Exception {
        Long id = givenPendingCommission(AFFILIATE_ID, new BigDecimal("50000"));
        BigDecimal before = walletRepo.balanceOf(AFFILIATE_ID);

        try (var executor = Executors.newVirtualThreadPerTaskExecutor()) {
            var start = new CountDownLatch(1);
            var futures = IntStream.range(0, 10)
                    .mapToObj(i -> executor.submit(() -> { start.await(); return payer.payOne(id); }))
                    .toList();
            start.countDown();
            int success = 0;
            for (var f : futures) {
                if (f.get()) success++;
            }
            assertThat(success).isEqualTo(1);
        }

        assertThat(walletRepo.balanceOf(AFFILIATE_ID)).isEqualByComparingTo(before.add(new BigDecimal("50000")));
    }
}
```

Ở production, thêm một cảnh báo cho trường hợp ngược lại: job **không chạy**. Ví dụ còn bản ghi `PENDING` của 2 ngày trước, hoặc cột `locked_at` trong bảng `shedlock` của job này quá 25 giờ chưa đổi.

---

## Câu chuyện STAR mẫu

> Thay bằng số liệu và bối cảnh dự án của bạn.

- **Situation:** Trước đợt sale cuối năm, team scale service từ 1 lên 3 instance. Đêm đầu tiên, job trả hoa hồng chạy trên cả 3 pod, cộng tiền gấp 3 cho khoảng 1.800 cộng tác viên, chi thừa khoảng 86 triệu. Khách cũng nhận 3 email nhắc thanh toán.
- **Task:** Em được giao chặn chạy trùng cho toàn bộ khoảng 12 job `@Scheduled` trong hệ thống, và xử lý số tiền đã cộng thừa.
- **Action:** Em viết script đối chiếu bảng giao dịch ví với bảng hoa hồng để tìm chính xác các giao dịch thừa, rồi tạo giao dịch điều chỉnh có duyệt của kế toán. Sau đó em thêm ShedLock với khóa lưu trong PostgreSQL cho tất cả job, viết lại các job liên quan tới tiền theo kiểu `UPDATE ... WHERE status = 'PENDING'` cộng unique constraint trên bảng giao dịch ví, và đổi job thành xử lý mọi bản ghi tồn đọng để tự bù khi bị lỡ một đêm. Em cũng viết test chạy song song để chứng minh một khoản chỉ được cộng một lần.
- **Result:** Từ đó không còn ca chạy trùng nào, kể cả qua nhiều lần deploy và scale lên 5 instance trong đợt sale sau. Job gửi email chuyển sang chia việc bằng `SKIP LOCKED` và chạy nhanh hơn khoảng 3 lần.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Ứng dụng chạy nhiều instance thì job `@Scheduled` bị chạy trùng. Bạn xử lý thế nào?"*

> "`@Scheduled` chỉ là bộ lập lịch trong một JVM, nên chạy bao nhiêu instance thì job chạy bấy nhiêu lần. Kể cả `replicas` bằng 1, lúc rolling update vẫn có một khoảng có 2 pod cùng chạy.
>
> Em xử lý bằng 2 lớp. Lớp thứ nhất là khóa để chỉ một instance chạy. Em hay dùng ShedLock lưu khóa trong DB có sẵn, đặt `lockAtMostFor` lớn hơn thời gian chạy lâu nhất của job, và `lockAtLeastFor` để tránh lệch đồng hồ giữa các pod. Job lớn gồm nhiều việc nhỏ thì em không khóa cả job, mà cho các instance cùng lấy việc bằng `FOR UPDATE SKIP LOCKED`.
>
> Lớp thứ hai là job phải idempotent, vì khóa nào cũng có lúc hỏng. Em không đọc trạng thái rồi mới ghi, mà dùng `UPDATE ... WHERE status = 'PENDING'` và chỉ làm tiếp khi cập nhật được 1 dòng, kèm unique constraint ở bảng giao dịch. Em cũng cho job xử lý mọi bản ghi tồn đọng chứ không chỉ của ngày hôm qua, để lỡ một lần thì lần sau tự bù.
>
> Dự án trước của em từng bị cộng hoa hồng gấp 3 khi scale lên 3 instance. Sau khi áp dụng cách này, không còn ca chạy trùng nào kể cả khi scale lên 5 instance."

---

## 6. Câu hỏi đào sâu

**"Job chạy lâu hơn `lockAtMostFor` thì chuyện gì xảy ra?"**

> Khóa hết hạn trong khi job vẫn đang chạy, nên lần lập lịch tiếp theo trên instance khác có thể giành được khóa và chạy chồng lên. ShedLock không tự gia hạn khóa. Vì vậy phải đặt `lockAtMostFor` lớn hơn hẳn thời gian chạy lâu nhất từng đo được, và theo dõi thời gian chạy thực tế của job.
>
> Đây cũng là lý do lớp idempotent là bắt buộc: dù hai lần chạy có chồng lên nhau thì `UPDATE ... WHERE status = 'PENDING'` vẫn đảm bảo mỗi khoản chỉ được trả một lần. Job mà thời gian chạy dao động quá lớn thì nên chuyển sang kiểu chia việc bằng `SKIP LOCKED`, mỗi batch ngắn, không cần khóa dài.

**"Sao không dùng Redis lock cho nhanh?"**

> Dùng được, nhất là khi các service không dùng chung database. Nhưng với job `@Scheduled` chạy vài lần mỗi ngày, tốc độ của khóa không quan trọng. Dùng DB có sẵn thì bớt được một phụ thuộc: Redis chết thì job vẫn chạy được.
>
> Với Redis lock thì cũng có cùng vấn đề khóa hết hạn khi job còn chạy, dù Redisson có cơ chế watchdog tự gia hạn khi không truyền `leaseTime`. Có một tranh luận nổi tiếng về Redlock: Martin Kleppmann chỉ ra rằng không khóa phân tán nào dựa trên thời gian hết hạn an toàn tuyệt đối nếu thiếu **fencing token**, tức một số tăng dần đi kèm khóa để bên ghi dữ liệu từ chối người giữ khóa cũ. Câu `UPDATE ... WHERE status = 'PENDING'` trong bài đóng vai trò gần giống fencing ở tầng dữ liệu.

**"Instance đang chạy job thì bị kill giữa chừng, phần còn lại thì sao?"**

> Những khoản đã trả thì đã commit, vì mỗi khoản một transaction. Những khoản chưa trả vẫn ở `PENDING`. Khóa tự hết hạn sau `lockAtMostFor`, nhưng ShedLock không chạy bù ngay, nên phần còn lại sẽ được xử lý ở lần chạy sau. Job của em đọc mọi bản ghi `PENDING` đến hết hôm qua, nên không bị bỏ sót. Nếu không thể chờ đến đêm sau thì có thể cho job chạy mỗi giờ: hầu hết các lần sẽ không có gì để làm và kết thúc ngay.

---

## 7. Ghi nhớ nhanh

- `@Scheduled` chạy trên **mọi instance**. Rolling update với 1 replica vẫn có lúc 2 pod chạy cùng lúc.
- **2 lớp bảo vệ:** khóa để chỉ một instance chạy (ShedLock) **và** job idempotent (`UPDATE ... WHERE status = 'PENDING'` + unique constraint).
- ShedLock: `lockAtMostFor` lớn hơn thời gian chạy lâu nhất, `lockAtLeastFor` chống lệch đồng hồ, `usingDbTime()`. Bị khóa thì **bỏ qua**, không chạy bù.
- Job lớn gồm nhiều việc nhỏ: chia việc bằng `FOR UPDATE SKIP LOCKED` thay vì khóa cả job.
- Viết job theo kiểu **tự bù**: xử lý mọi bản ghi tồn đọng, không chỉ "của hôm qua". Cảnh báo cả khi job **không chạy**.
