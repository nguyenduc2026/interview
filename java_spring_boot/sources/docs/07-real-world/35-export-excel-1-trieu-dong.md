---
title: "Bấm \"Xuất Excel\" 1 triệu dòng thì server sập"
number: 35
read_time: 11
frequency: 4
level: Mid
description: "OOM và 504 khi export: đọc DB theo keyset, ghi bằng `SXSSFWorkbook`, giới hạn 1.048.576 dòng mỗi sheet, BOM cho CSV tiếng Việt, job bất đồng bộ + S3."
tags:
  - export
  - excel
  - performance
  - jdbc
  - async
---

# Bài 35: Bấm "Xuất Excel" 1 triệu dòng thì server sập

> **Phần 7: Bài toán thực tế ở dự án** · Thời gian đọc: ~11 phút · Stack: Java 21, Spring Boot 3.x, PostgreSQL, Apache POI 5.x, S3/MinIO
>
> **Sau bài này bạn trả lời được:** Export dữ liệu lớn mà không bị OOM thế nào? Vì sao không nên export đồng bộ trong một HTTP request? Đọc hàng triệu dòng từ DB mà không tốn RAM thế nào?

---

## 1. Bối cảnh

Kế toán cần file Excel toàn bộ đơn hàng năm 2025 để quyết toán, khoảng **1,2 triệu dòng**. Họ vào trang admin và bấm "Xuất Excel".

Chuyện xảy ra sau đó:

1. Khoảng 60 giây sau, trình duyệt nhận **504 Gateway Timeout** từ Nginx.
2. Trong lúc đó, các API khác cũng chậm hẳn đi. Grafana cho thấy heap tăng thẳng lên mức tối đa, GC chạy liên tục.
3. Kế toán tưởng bị lỗi nên **bấm thêm 2 lần nữa**.
4. Pod bị restart, log ghi lại:

```
java.lang.OutOfMemoryError: Java heap space
	at org.apache.poi.xssf.usermodel.XSSFSheet.createRow(...)
```

Code export lúc đó:

```java
@GetMapping("/admin/orders/export")
public void export(@RequestParam int year, HttpServletResponse res) throws IOException {
    List<Order> orders = orderRepo.findAllByYear(year);            // (1)

    try (var wb = new XSSFWorkbook()) {                            // (2)
        Sheet sheet = wb.createSheet("Orders");
        int r = 0;
        for (Order o : orders) {
            Row row = sheet.createRow(r++);
            row.createCell(0).setCellValue(o.getCode());
            row.createCell(1).setCellValue(o.getCustomer().getName());   // (3)
            row.createCell(2).setCellValue(o.getTotal().doubleValue());
            ...
        }
        res.setContentType("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet");
        wb.write(res.getOutputStream());                           // (4)
    }
}
```

Với 1.000 dòng ở môi trường test thì chạy nhanh. Lên production với 1,2 triệu dòng thì sập.

---

## 2. Vì sao xảy ra

Đoạn code trên gom **toàn bộ dữ liệu vào RAM cùng một lúc**, qua nhiều lớp:

```
PostgreSQL ──► (1) List<Order>: 1,2 triệu entity       ┐
                   + snapshot của từng entity để        │
                     Hibernate làm dirty checking        │  tất cả nằm trong heap
           ──► (2) XSSFWorkbook: 1,2 triệu Row,          │  CÙNG MỘT LÚC
                   hàng triệu Cell object               │
           ──► (4) Ghi ra response                       ┘
```

| Vị trí | Vấn đề |
|---|---|
| (1) `findAllByYear` trả `List<Order>` | 1,2 triệu entity nằm trong persistence context. Hibernate còn giữ thêm một bản snapshot cho mỗi entity để so sánh khi flush |
| (2) `XSSFWorkbook` | Giữ **toàn bộ sheet trong RAM**, mỗi ô là một object. File `.xlsx` trên đĩa là XML đã nén, nên trong RAM nó lớn hơn kích thước file rất nhiều lần |
| (3) `o.getCustomer().getName()` | N+1 (bài 09): thêm khoảng 1,2 triệu câu query |
| (4) Chạy đồng bộ trong HTTP request | Mất vài phút, vượt timeout của Nginx. Người dùng bấm lại thì tải nhân lên |

Thêm một cái bẫy mà ít người để ý: **một sheet Excel chỉ chứa tối đa 1.048.576 dòng**. Dù có đủ RAM thì dòng thứ 1.048.577 vẫn làm POI ném `IllegalArgumentException`.

> **Quy tắc: dữ liệu lớn phải đi qua ứng dụng như dòng chảy, không được chứa lại. Đọc từng phần, ghi từng phần, để RAM sử dụng không tăng theo số dòng. Việc nặng thì không làm trong HTTP request.**

---

## 3. Các cách làm

Cần sửa 3 tầng độc lập nhau: **đọc DB**, **ghi file**, và **cách chạy**.

### 3.1. Đọc DB: không load toàn bộ

**Cách A: Keyset pagination theo từng chunk (nên dùng cho job export)**

```sql
SELECT o.id, o.code, o.created_at, c.name AS customer_name, o.total, o.status
FROM orders o
JOIN customers c ON c.id = o.customer_id      -- ✓ JOIN luôn, không có N+1
WHERE o.created_at >= :from AND o.created_at < :to
  AND o.id > :lastId                          -- ✓ keyset, không dùng OFFSET
ORDER BY o.id
LIMIT 5000
```

Mỗi lần chỉ lấy 5.000 dòng, xử lý xong thì bỏ, rồi lấy tiếp từ `lastId`. Mỗi query ngắn, không giữ transaction lâu, và nếu lỗi giữa chừng thì có thể chạy tiếp từ `lastId`.

> Đừng dùng `OFFSET`. `OFFSET 1000000` bắt DB đọc rồi bỏ đi 1 triệu dòng, nên trang càng về sau càng chậm (bài 20).

**Cách B: Stream bằng cursor của database**

```java
// Spring Data JPA: trả về projection, không trả về entity
@QueryHints(@QueryHint(name = "org.hibernate.fetchSize", value = "1000"))
@Query("""
    select new com.shop.export.OrderExportRow(o.id, o.code, o.createdAt, c.name, o.total, o.status)
    from Order o join o.customer c
    where o.createdAt >= :from and o.createdAt < :to
    """)
Stream<OrderExportRow> streamForExport(LocalDateTime from, LocalDateTime to);

// Bắt buộc gọi trong transaction và phải đóng stream
@Transactional(readOnly = true)
public void export(...) {
    try (Stream<OrderExportRow> rows = repo.streamForExport(from, to)) {
        rows.forEach(writer::write);
    }
}
```

Hai cái bẫy của cách B:

- **Với PostgreSQL, `fetchSize` chỉ có tác dụng khi `autoCommit = false`**, tức là phải nằm trong transaction. Nếu không, driver vẫn kéo **toàn bộ** kết quả về RAM, không có lỗi hay cảnh báo nào.
- **Phải stream DTO, không stream entity.** Stream entity thì từng entity vẫn tích lũy trong persistence context, cuối cùng vẫn OOM, trừ khi bạn tự `entityManager.detach()` từng cái.

### 3.2. Ghi file: không giữ cả workbook trong RAM

**Cách A: `SXSSFWorkbook` khi bắt buộc phải là `.xlsx`**

```java
// Trước
var wb = new XSSFWorkbook();          // ✗ giữ mọi dòng trong RAM

// Sau
var wb = new SXSSFWorkbook(100);      // ✓ chỉ giữ 100 dòng gần nhất, còn lại ghi xuống file tạm
wb.setCompressTempFiles(true);        // nén file tạm, đỡ tốn đĩa
...
wb.dispose();                         // xóa file tạm sau khi ghi xong
```

SXSSF là "streaming": khi vượt quá 100 dòng thì các dòng cũ được ghi xuống đĩa và **không sửa lại được nữa**. Với export thì chỉ ghi một chiều từ trên xuống, nên không ảnh hưởng gì.

Hai lưu ý nữa khi dùng POI:

- **Tạo `CellStyle` một lần rồi dùng lại.** Tạo style mới cho mỗi ô thì sẽ chạm giới hạn số style của file `.xlsx` (khoảng 64.000) và file bị lỗi.
- **Quá 1 triệu dòng thì tách sang sheet mới.**

**Cách B: CSV, nhẹ nhất (hỏi nghiệp vụ trước)**

Kế toán thường chỉ cần mở bằng Excel để lọc và tính tổng, nên CSV là đủ. CSV ghi thẳng bằng `BufferedWriter`, không cần POI, không giới hạn số dòng, file nhỏ hơn và ghi nhanh hơn.

```java
try (var out = new BufferedWriter(new OutputStreamWriter(
        Files.newOutputStream(tmp), StandardCharsets.UTF_8))) {
    out.write('﻿');   // ✓ BOM: thiếu cái này thì Excel mở file UTF-8 sẽ lỗi font tiếng Việt
    out.write("Mã đơn,Ngày,Khách hàng,Tổng tiền,Trạng thái\n");
    reader.forEach(year, r -> writeCsvLine(out, r));
}
```

> **CSV injection:** ô bắt đầu bằng `=`, `+`, `-`, `@` sẽ bị Excel hiểu là công thức. Nếu tên khách hàng là `=HYPERLINK(...)` thì người mở file có thể bị lừa bấm vào link độc hại. Ô nào bắt đầu bằng các ký tự này thì thêm dấu `'` ở đầu.

### 3.3. Cách chạy: job bất đồng bộ, không làm trong request

```
Admin ── POST /exports ──► tạo export_job (PENDING) ──► trả 202 + jobId ngay lập tức
                                     │
                         Worker (tối đa 2 job chạy cùng lúc)
                                     │
                     đọc DB theo chunk → ghi file tạm → upload S3/MinIO
                                     │
                        export_job = DONE + file_key
                                     │
Admin ── GET /exports/{id} ──► trạng thái, tiến độ, link tải (presigned URL, hết hạn sau 15 phút)
```

- **Giới hạn số job chạy cùng lúc** bằng thread pool riêng, để export không chiếm hết CPU, RAM và connection DB của các API khác.
- **Chống bấm nhiều lần:** cùng người dùng, cùng tham số, mà đang có job `RUNNING` thì trả lại job đó, không tạo job mới.
- **File đi thẳng từ S3 về trình duyệt** qua presigned URL, không đi qua server.

### So sánh các cách làm

| Cách làm | Ưu điểm | Nhược điểm | Khi nào chọn |
|---|---|---|---|
| `findAll` + `XSSFWorkbook`, đồng bộ (code ban đầu) | Viết nhanh nhất | OOM, timeout, chặn API khác | Chỉ khi chắc chắn dưới vài nghìn dòng |
| Stream DB + `SXSSFWorkbook`, đồng bộ qua `StreamingResponseBody` | RAM ổn định, không cần hạ tầng thêm | Vẫn có thể timeout, đứt mạng là làm lại từ đầu, giữ connection DB lâu | Vài chục nghìn đến vài trăm nghìn dòng, chạy xong trong vài chục giây |
| **Keyset chunk + SXSSF/CSV + job bất đồng bộ + S3** | Không timeout, giới hạn được tải, tải lại file nhiều lần, theo dõi được tiến độ | Phải có bảng job, storage, màn hình trạng thái | Từ vài trăm nghìn dòng trở lên, hoặc export được dùng thường xuyên |
| Export từ read replica hoặc data warehouse | Không đụng tới DB chính | Dữ liệu có độ trễ, cần thêm hạ tầng | Báo cáo rất lớn, chạy định kỳ (bài 42) |

---

## 4. Code sau khi sửa

### Đọc dữ liệu theo keyset

```java
public record OrderExportRow(long id, String code, LocalDateTime createdAt,
                             String customerName, BigDecimal total, String status) {}

@Repository
@RequiredArgsConstructor
public class OrderExportReader {

    private static final int PAGE_SIZE = 5_000;
    private static final String SQL = """
        SELECT o.id, o.code, o.created_at, c.name AS customer_name, o.total, o.status
        FROM orders o JOIN customers c ON c.id = o.customer_id
        WHERE o.created_at >= ? AND o.created_at < ? AND o.id > ?
        ORDER BY o.id
        LIMIT ?
        """;

    private static final RowMapper<OrderExportRow> MAPPER = (rs, i) -> new OrderExportRow(
        rs.getLong("id"), rs.getString("code"), rs.getObject("created_at", LocalDateTime.class),
        rs.getString("customer_name"), rs.getBigDecimal("total"), rs.getString("status"));

    private final JdbcTemplate jdbc;

    public void forEach(int year, Consumer<OrderExportRow> consumer) {
        var from = LocalDate.of(year, 1, 1).atStartOfDay();
        var to = from.plusYears(1);
        long lastId = 0;
        List<OrderExportRow> page;
        do {
            page = jdbc.query(SQL, MAPPER, from, to, lastId, PAGE_SIZE);
            page.forEach(consumer);
            if (!page.isEmpty()) lastId = page.getLast().id();   // getLast(): Java 21
        } while (page.size() == PAGE_SIZE);
    }
}
```

> Query này cần index phù hợp. Với dữ liệu nhiều năm, hãy xem `EXPLAIN` để chắc chắn không bị quét toàn bảng (bài 17).

### Ghi file xlsx kiểu streaming, tự tách sheet

```java
public class XlsxOrderWriter implements AutoCloseable {

    private final SXSSFWorkbook wb = new SXSSFWorkbook(100);
    private final int maxRowsPerSheet;
    private final CellStyle dateStyle;      // ✓ tạo 1 lần, dùng lại cho mọi ô
    private Sheet sheet;
    private int rowIdx;
    private int sheetNo;

    public XlsxOrderWriter(int maxRowsPerSheet) {
        this.maxRowsPerSheet = maxRowsPerSheet;
        wb.setCompressTempFiles(true);
        dateStyle = wb.createCellStyle();
        dateStyle.setDataFormat(wb.getCreationHelper().createDataFormat().getFormat("dd/MM/yyyy HH:mm"));
        newSheet();
    }

    public void write(OrderExportRow r) {
        if (rowIdx > maxRowsPerSheet) newSheet();          // dòng 0 là header
        Row row = sheet.createRow(rowIdx++);
        row.createCell(0).setCellValue(r.code());
        Cell date = row.createCell(1);
        date.setCellValue(r.createdAt());
        date.setCellStyle(dateStyle);
        row.createCell(2).setCellValue(r.customerName());
        row.createCell(3).setCellValue(r.total().doubleValue());
        row.createCell(4).setCellValue(r.status());
    }

    public void writeTo(OutputStream out) throws IOException { wb.write(out); }

    private void newSheet() {
        sheet = wb.createSheet("Orders " + (++sheetNo));
        rowIdx = 0;
        Row h = sheet.createRow(rowIdx++);
        String[] headers = {"Mã đơn", "Ngày tạo", "Khách hàng", "Tổng tiền", "Trạng thái"};
        for (int i = 0; i < headers.length; i++) h.createCell(i).setCellValue(headers[i]);
    }

    @Override
    public void close() throws IOException {
        wb.dispose();   // xóa file tạm
        wb.close();
    }
}
```

### Job export bất đồng bộ

```java
@Configuration
class ExportConfig {
    @Bean
    ThreadPoolTaskExecutor exportExecutor() {
        var ex = new ThreadPoolTaskExecutor();
        ex.setCorePoolSize(2);          // ✓ tối đa 2 export chạy cùng lúc
        ex.setMaxPoolSize(2);
        ex.setQueueCapacity(20);        // đầy hàng đợi → TaskRejectedException → trả 429
        ex.setThreadNamePrefix("export-");
        return ex;
    }
}

@Service
@RequiredArgsConstructor
@Slf4j
public class OrderExportService {

    private static final int MAX_ROWS_PER_SHEET = 1_000_000;

    private final ExportJobRepository jobRepo;
    private final OrderExportReader reader;
    private final FileStorage storage;                 // wrapper cho S3/MinIO
    private final ThreadPoolTaskExecutor exportExecutor;

    public ExportJob request(long adminId, int year) {
        return jobRepo.findActive(adminId, "ORDERS", year)          // ✓ đang chạy thì trả job cũ
            .orElseGet(() -> {
                ExportJob job = jobRepo.save(ExportJob.pending(adminId, "ORDERS", year));
                exportExecutor.execute(() -> run(job.getId(), year));
                return job;
            });
    }

    void run(UUID jobId, int year) {
        jobRepo.markRunning(jobId);
        Path tmp = null;
        try (var writer = new XlsxOrderWriter(MAX_ROWS_PER_SHEET)) {
            tmp = Files.createTempFile("orders-", ".xlsx");
            var count = new AtomicLong();

            reader.forEach(year, row -> {
                writer.write(row);
                if (count.incrementAndGet() % 50_000 == 0) jobRepo.updateProgress(jobId, count.get());
            });

            try (var out = Files.newOutputStream(tmp)) {
                writer.writeTo(out);
            }
            String key = storage.upload(tmp, "exports/%s.xlsx".formatted(jobId));
            jobRepo.markDone(jobId, key, count.get());
        } catch (Exception e) {
            log.error("Export {} thất bại", jobId, e);
            jobRepo.markFailed(jobId, e.getMessage());
        } finally {
            deleteQuietly(tmp);
        }
    }
}
```

```java
@RestController
@RequestMapping("/admin/exports")
@RequiredArgsConstructor
class ExportController {

    private final OrderExportService service;
    private final FileStorage storage;
    private final ExportJobRepository jobRepo;

    @PostMapping("/orders")
    ResponseEntity<ExportJobDto> create(@RequestParam int year, @AuthenticationPrincipal AdminUser admin) {
        return ResponseEntity.accepted().body(ExportJobDto.from(service.request(admin.id(), year)));
    }

    @GetMapping("/{id}")
    ExportJobDto status(@PathVariable UUID id) {
        ExportJob job = jobRepo.findById(id).orElseThrow();
        String url = job.isDone() ? storage.presignedUrl(job.getFileKey(), Duration.ofMinutes(15)) : null;
        return ExportJobDto.from(job, url);
    }
}
```

> Kiểm tra quyền: `GET /exports/{id}` phải xác nhận job đó thuộc về người đang gọi, nếu không thì sẽ dính IDOR (bài 57). Phần này lược bỏ cho gọn.

### Kiểm chứng: chạy với heap nhỏ, đừng đoán

Chạy app với `-Xmx512m` rồi export 1,2 triệu dòng, theo dõi heap qua `GET /actuator/metrics/jvm.memory.used` (hoặc VisualVM, JFR):

| | Code cũ | Code mới |
|---|---|---|
| Heap | Tăng liên tục đến khi `OutOfMemoryError` | Lên xuống theo hình răng cưa quanh một mức cố định, không tăng theo số dòng |
| Số query | Khoảng 1,2 triệu (N+1) | Khoảng 240 (1,2 triệu / 5.000) |
| Request HTTP | Treo đến khi 504 | Trả `202` gần như ngay lập tức |
| API khác trong lúc export | Chậm hẳn | Gần như không bị ảnh hưởng |

Viết unit test cho việc tách sheet, dùng giới hạn nhỏ để không phải sinh 1 triệu dòng:

```java
@Test
void tachSheetKhiVuotGioiHan() throws IOException {
    var out = new ByteArrayOutputStream();
    try (var writer = new XlsxOrderWriter(3)) {                 // 3 dòng dữ liệu mỗi sheet
        IntStream.rangeClosed(1, 7).forEach(i -> writer.write(sampleRow(i)));
        writer.writeTo(out);
    }
    try (var wb = new XSSFWorkbook(new ByteArrayInputStream(out.toByteArray()))) {
        assertThat(wb.getNumberOfSheets()).isEqualTo(3);        // 3 + 3 + 1
        assertThat(wb.getSheetAt(2).getLastRowNum()).isEqualTo(1);   // header + 1 dòng
    }
}
```

---

## Câu chuyện STAR mẫu

> Thay bằng số liệu và bối cảnh dự án của bạn.

- **Situation:** Chức năng xuất Excel đơn hàng làm server sập mỗi kỳ quyết toán (khoảng 1,2 triệu dòng), kéo theo toàn bộ API admin chậm trong 5–10 phút.
- **Task:** Em cần làm cho export chạy ổn định ở mọi kích thước dữ liệu mà không ảnh hưởng đến người dùng khác.
- **Action:** Em đo heap và thấy 3 nguyên nhân: load toàn bộ entity, `XSSFWorkbook` giữ cả file trong RAM, và N+1. Em đổi sang đọc theo keyset 5.000 dòng mỗi lần bằng JDBC projection, ghi bằng `SXSSFWorkbook`, chuyển export thành job bất đồng bộ giới hạn 2 job chạy cùng lúc, và upload file lên S3 rồi trả presigned URL.
- **Result:** Export 1,2 triệu dòng chạy ổn định với heap 512MB, không còn sự cố nào trong các kỳ quyết toán sau đó. API admin không còn bị chậm khi có người export.

---

## 5. Trả lời phỏng vấn

**Câu hỏi:** *"Export 1 triệu dòng ra Excel thì bạn làm thế nào?"*

> "Em xử lý ở 3 tầng. Tầng đọc: không load toàn bộ mà đọc theo keyset pagination, mỗi lần vài nghìn dòng, lấy thẳng DTO bằng JOIN để tránh N+1 và tránh persistence context của Hibernate. Nếu dùng stream bằng cursor với PostgreSQL thì phải nhớ là fetchSize chỉ có tác dụng khi chạy trong transaction.
>
> Tầng ghi: dùng `SXSSFWorkbook` để chỉ giữ một cửa sổ khoảng 100 dòng trong RAM, quá 1 triệu dòng thì tách sheet vì Excel giới hạn khoảng 1,048 triệu dòng mỗi sheet. Nếu nghiệp vụ chấp nhận thì em đề xuất dùng CSV, nhẹ hơn nhiều.
>
> Tầng chạy: không export trong HTTP request, mà tạo job bất đồng bộ, giới hạn số job chạy cùng lúc, upload file lên S3 rồi trả link presigned. Dự án trước của em từng bị OOM khi export 1,2 triệu dòng, sau khi sửa thì chạy ổn định chỉ với heap 512MB."

---

## 6. Câu hỏi đào sâu

**"Trong lúc export chạy, có người sửa dữ liệu. File có nhất quán không?"**

> Với keyset theo nhiều query thì **không phải snapshot**: mỗi chunk đọc ở một thời điểm khác nhau. Cách xử lý tùy yêu cầu. Chỉ lấy dữ liệu tạo trước thời điểm bắt đầu job (`created_at < job.startedAt`). Hoặc đọc tất cả trong một transaction `REPEATABLE READ` read-only bằng cursor, nhưng transaction kéo dài sẽ cản VACUUM của PostgreSQL dọn dẹp. Hoặc export từ read replica. Với báo cáo quyết toán, thường chốt theo khoảng thời gian đã đóng là đủ.

**"Dùng Virtual Threads (Java 21) cho export có nhanh hơn không?"**

> Gần như không. Virtual Threads giúp khi có **rất nhiều tác vụ chủ yếu ngồi chờ IO**. Export thì nặng về CPU và RAM khi ghi file, và ta lại **muốn giới hạn** chỉ vài job chạy cùng lúc. Dùng pool platform thread nhỏ ở đây là hợp lý.

**"Sao không export thẳng từ DB bằng lệnh `COPY ... TO`?"**

> `COPY (SELECT ...) TO STDOUT WITH CSV` của PostgreSQL rất nhanh, và có thể gọi qua `CopyManager` của driver JDBC để stream thẳng ra file. Đây là lựa chọn tốt khi chỉ cần CSV thô. Nhược điểm là khó định dạng (ngày tháng, tiền, tiếng Việt có dấu, tách sheet) và logic định dạng nằm trong SQL.

---

## 7. Ghi nhớ nhanh

- 3 nguyên nhân OOM: `List` toàn bộ entity, `XSSFWorkbook` giữ cả file, N+1.
- Đọc theo **keyset chunk** hoặc stream với `fetchSize`. Với PostgreSQL, `fetchSize` chỉ có tác dụng **trong transaction**. Stream **DTO**, không stream entity.
- Ghi bằng **`SXSSFWorkbook(100)`**, dùng lại `CellStyle`, tách sheet trước mốc **1.048.576 dòng**. CSV thì nhớ thêm **BOM** cho tiếng Việt.
- Không export trong HTTP request: **job bất đồng bộ + giới hạn số job + S3 presigned URL + chống bấm trùng**.
- Kiểm chứng bằng cách chạy với `-Xmx` nhỏ và xem đồ thị heap.
