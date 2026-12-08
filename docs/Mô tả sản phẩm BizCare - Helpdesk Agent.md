# Helpdesk Agent

*SE373 - Nhóm 02 - 18/10/2026*

## 1. Tổng quan

BizCare là nền tảng trợ lý chăm sóc khách hàng (CSKH) bằng AI dành cho doanh nghiệp nhỏ tại Việt Nam, vận hành theo mô hình multi-tenant. Mỗi doanh nghiệp có một workspace riêng để tự nạp tài liệu tri thức và cấu hình trợ lý. Doanh nghiệp có thể tích hợp trợ lý vào website của doanh nghiệp (thông qua chat widget) hoặc fanpage Facebook (Messenger chatbot).

Trợ lý tự hiểu ý định và trích xuất thông tin từ tin nhắn của khách để trả lời câu hỏi về sản phẩm, dịch vụ, chính sách kèm trích dẫn nguồn. Trợ lý tra cứu đơn hàng và lịch hẹn, hoặc tạo ticket cho khiếu nại chưa giải quyết xong. BizCare hỗ trợ ghi nhớ ngữ cảnh hội thoại và hồ sơ khách hàng cho những khách quay lại.

Sản phẩm được xây theo kiến trúc **agent = model + harness**. Model sinh văn bản và đưa ra quyết định. Harness giúp model truy cập kho tri thức theo workspace, hiện thực hóa quyết định hành động thông qua các công cụ kết nối hệ thống doanh nghiệp, và truy cập bộ nhớ hồ sơ khách hàng. Ngoài tương tác với model, harness giúp che dữ liệu cá nhân để bảo vệ sự riêng tư của khách hàng, và lưu trace để truy cứu.

### 1.1. Bối cảnh

Phần lớn câu hỏi các doanh nghiệp nhỏ thường nhận thông qua các kênh CSKH như Messenger fanpage hay cửa sổ chat trên trang web doanh nghiệp thường lặp lại các vấn đề như giá của sản phẩm/dịch vụ, tình trạng tồn kho, tình trạng vận chuyển, chính sách đổi trả/bảo hành, hay hướng dẫn sử dụng cơ bản. Nhân viên CSKH dễ quá tải vào giờ cao điểm.

Một chatbot CSKH trả lời sai chính sách, hứa giảm giá tuỳ tiện hoặc để lộ dữ liệu khách gây thiệt hại thật cho doanh nghiệp. BizCare giải quyết cả hai vấn đề: trợ lý tự xử lý các câu hỏi lặp lại để giảm tải cho nhân viên CSKH, đồng thời được kiểm soát để không trả lời sai chính sách, không hứa tuỳ tiện và không lộ dữ liệu khách. Các tính năng chính của BizCare:

- **Trả lời có căn cứ:** trợ lý trả lời về giá, dịch vụ và chính sách dựa trên tài liệu do chính doanh nghiệp nạp, kèm nguồn trích dẫn để khách và nhân viên kiểm chứng được. Câu hỏi nằm ngoài tài liệu thì trợ lý nói rõ là chưa có thông tin thay vì đoán.
- **Hiểu tin nhắn như khách thật sự viết:** trợ lý đọc được tin nhắn viết tắt, không dấu, có emoji hoặc chứa nhiều ý; tự rút ra ý định cùng các thông tin cần thiết (mã đơn, số điện thoại, sản phẩm, ngày giờ...) và chỉ hỏi lại đúng thông tin còn thiếu.
- **Tra cứu đơn hàng và lịch hẹn chính xác:** trợ lý tự động tra cứu trạng thái đơn hàng, tình trạng tồn kho và hỗ trợ thao tác lịch hẹn trực tiếp qua hệ thống doanh nghiệp.
- **Không bỏ sót yêu cầu:** khiếu nại và yêu cầu chưa xử lý xong được ghi thành ticket; khách nhận mã ticket và hỏi lại tiến độ khi cần.
- **Nhớ khách hàng:** trợ lý giữ được mạch của hội thoại dài và nhận ra khách quay lại, dùng lại thông tin khách từng cung cấp như cách xưng hô hoặc size giày thường mua.
- **Kiểm tra trước khi gửi:** mỗi câu trả lời được một agent riêng rà soát về chính sách, giọng thương hiệu và an toàn dữ liệu; câu trả lời không đạt sẽ bị sửa hoặc chặn, ví dụ khi chứa cam kết hoàn tiền, đổi trả hay giảm giá.
- **Bảo vệ dữ liệu:** thông tin nhạy cảm của khách (CCCD, số thẻ, OTP, mật khẩu) được che trước khi lưu; dữ liệu của mỗi doanh nghiệp nằm trong workspace riêng, tách biệt với doanh nghiệp khác.

### 1.2. Mục tiêu

1. Các câu trả lời dựa trên tài liệu, có dẫn nguồn để làm minh chứng.
2. Câu hỏi ngoài kho tri thức được trả lời bằng mẫu "chưa có thông tin" và đề nghị tạo ticket hỗ trợ.
3. Tra cứu trạng thái đơn hàng, tình trạng tồn kho và thao tác lịch hẹn chính xác qua công cụ tích hợp với cơ chế xác minh thông tin khách hàng.
4. Ghi nhận khiếu nại và yêu cầu chưa xử lý xong thành ticket có cấu trúc, theo dõi được vòng đời.
5. Giữ ngữ cảnh dài hạn, nhận ra khách quay lại, và bảo vệ dữ liệu cá nhân của khách.
6. Giảm thiểu số lượng câu trả lời lỗi đến khách hàng thông qua reviewer.
7. Mọi hành vi có thể đo lường và kiểm chứng được bằng bộ kiểm thử.

### 1.3. Người dùng

| Vai trò | Việc chính trên hệ thống |
|---|---|
| Chủ doanh nghiệp / quản trị workspace | Đăng ký workspace; nạp tài liệu tri thức; cấu hình trợ lý (tên, lời chào, giọng thương hiệu, giờ làm việc); cấu hình doanh nghiệp; lấy mã nhúng widget hoặc kết nối fanpage. |
| Nhân viên CSKH | Xem và xử lý ticket do agent tạo; tiếp nhận các yêu cầu cần xử lý thủ công; cập nhật trạng thái ticket; tra cứu trace của từng lượt agent xử lý. |
| Khách hàng cuối | Chat với trợ lý qua widget trên website hoặc Messenger của fanpage để hỏi đáp, tra cứu đơn hàng, lịch hẹn hoặc gửi yêu cầu hỗ trợ. |

### 1.4. Phạm vi

#### 1.4.1. Trong phạm vi

- Hiểu văn bản tiếng Việt. Bao gồm từ viết tắt, không dấu, có emoji, nhiều ý trong một tin.
- Kênh website chat widget và/hoặc Facebook Messenger.
- Tính năng agent phủ đủ sáu use case được định nghĩa ở mục 3.
- Phần mềm gồm Portal cho doanh nghiệp, kênh khách hàng và Inbox cho nhân viên.
- Tích hợp với hệ thống của doanh nghiệp qua API.

#### 1.4.2. Ngoài phạm vi

- Gọi thoại, video call, nhận diện giọng nói.
- Zalo OA, Instagram, TikTok, email.
- Quy trình hoàn tiền, đổi trả, giảm giá có người duyệt.
- Quy trình tự động phân loại và chuyển giao hội thoại nâng cao (handoff) theo độ khẩn.
- Tự động crawl website để dựng kho tri thức.
- Đưa bộ tool thành MCP server.
- Kết xuất báo cáo tổng hợp theo yêu cầu cho chủ doanh nghiệp.
- Tích hợp ERP, POS, cổng thanh toán.
- Xuất hoá đơn điện tử.

#### 1.4.3. Xử lý yêu cầu ngoài phạm vi

Tin nhắn của khách vẫn có thể chứa ý định ngoài phạm vi (hoàn tiền, đổi trả, giảm giá hoặc yêu cầu nhân viên can thiệp). Với các ý định này, trợ lý không đưa ra bất kỳ cam kết nào về tiền hoặc ưu đãi. Trợ lý trả lời thông tin chung có trong kho tri thức (ví dụ điều kiện đổi trả) nếu có, sau đó tạo ticket kèm các thông tin đã trích xuất để nhân viên CSKH xử lý.

---

## 2. Môi trường làm việc của agent

### 2.1. Tổng quan về các doanh nghiệp mẫu

Sản phẩm được kiểm chứng trên hai doanh nghiệp mẫu, hư cấu:

| Workspace | Ngành | Nghiệp vụ chính cho trợ lý | Tên, địa chỉ |
|---|---|---|---|
|`moc-mien-florist`|Bán lẻ|1. Tư vấn hoa tươi<br/>2. Kiểm tra tồn kho<br/>3. Đặt/Đổi/Hủy đơn đặt hoa|Mộc Miên Florist, Cần Thơ|
|`iron-viet-fitness`|Dịch vụ|1. Tư vấn gói tập, lớp học & PT (giá, lịch, sức chứa, khuyến mãi)<br/>2. Tra cứu thẻ hội viên & hỗ trợ bảo lưu/hoàn tiền<br/>3. Đặt/Đổi/Hủy lớp học và buổi PT|Iron Việt Fitness, Hồ Chí Minh|

Mỗi workspace đều có:

- Ít nhất 20 tài liệu (FAQ, bảng giá, chính sách đổi trả và bảo hành, hướng dẫn đặt lịch, giờ mở cửa, chi nhánh, giọng thương hiệu) trong bốn định dạng: Plaintext, PDF, CSV, XLSX.
- API doanh nghiệp tham khảo.
- File chính sách bao gồm các giá trị như ngưỡng hoàn tiền, số ngày đổi trả, mức giảm giá tối đa được đề xuất và danh mục việc phải duyệt. Reviewer đối chiếu với tệp này.
- File mô tả giọng thương hiệu bao gồm xưng hô, ứng xử, từ cấm và độ dài câu trả lời.
- Tài liệu có phiên bản khi chính sách thay đổi.

#### 2.1.a Danh mục tài liệu của Mộc Miên Florist

| # | Tệp | Định dạng | Nội dung |
|---|---|---|---|
| 01 | 01-gioi-thieu-moc-mien.md | Markdown | Câu chuyện, giá trị, sản phẩm, kênh liên hệ |
| 02 | 02-chi-nhanh-gio-mo-cua.md | Markdown | Chi nhánh, giờ mở cửa, ngày cao điểm, lịch Tết Đinh Mùi 2027 |
| 03 | 03-faq-tong-hop.md | Markdown | 26 câu hỏi thường gặp |
| 04 | 04-huong-dan-dat-hoa.md | Markdown | Kênh đặt, thông tin cần, quy trình, trạng thái đơn |
| 05 | 05-giao-hang-khung-gio-phi-ship.md | Markdown | Khung giờ, thời gian chuẩn bị, khu vực, hỏa tốc, giao lại |
| 06 | 06-chinh-sach-doi-lich-huy-don.md | Markdown | Đổi lịch, huỷ, mức hoàn, ví dụ tính |
| 07 | 07-chinh-sach-doi-tra.md | Markdown | Thời hạn đổi trả theo nhóm, bằng chứng, phương án |
| 08 | 08-cam-ket-do-tuoi.md | Markdown | Bảo hành độ tươi theo loại hoa |
| 09 | 09-chinh-sach-hoan-tien.md | Markdown | Trường hợp hoàn, ngưỡng duyệt, bồi hoàn giao trễ, thời gian tiền về |
| 10 | 10-thanh-toan-hoa-don.md | Markdown | Hình thức thanh toán, COD, trả trước, VAT |
| 11 | 11-chuong-trinh-thanh-vien.md | Markdown | Hạng thành viên, tích điểm, không cộng dồn |
| 12 | 12-khuyen-mai-thang-10-11-2026.md | Markdown | Khuyến mãi 20/10, 20/11, Black Friday, mã hết hạn |
| 13 | 13-goi-hoa-dinh-ky.md | Markdown | 4 gói, giá theo kỳ hạn, lịch âm, tạm ngưng/huỷ |
| 14 | 14-dat-lich-tu-van-hoa-cuoi-su-kien.md | Markdown | Đặt lịch tư vấn, hợp đồng, hoàn cọc |
| 15 | 15-hoa-chia-buon.md | Markdown | Sản phẩm, nghi thức, băng đen, giọng giao tiếp |
| 16 | 16-hoa-doanh-nghiep.md | Markdown | Đơn số lượng lớn, công nợ, hoá đơn |
| 17 | 17-quy-trinh-xu-ly-khieu-nai.md | Markdown | Các bước, khung xử lý, chuyển cấp |
| 18 | 18-chinh-sach-bao-mat.md | Markdown | Dữ liệu thu thập, xác minh, quyền khách hàng |
| 19 | 19-huong-dan-cham-soc-hoa.html | HTML | Chăm sóc theo từng loại hoa, an toàn thú cưng |
| 20 | 20-y-nghia-hoa-goi-y-dip-tang.html | HTML | Ý nghĩa hoa, gợi ý mẫu theo dịp |
| 21 | 21-goi-y-loi-chuc-tren-thiep.html | HTML | Mẫu lời chúc, băng rôn, băng đen |
| 22 | 22-bang-gia-hoa-cuoi-su-kien-2026.pdf | PDF | 9 gói sự kiện, hạng mục thêm, phụ phí |
| 23 | 23-dieu-khoan-hop-dong-hoa-su-kien.pdf | PDF | Điều khoản hợp đồng (cọc, đổi ngày, huỷ, bất khả kháng) |
| 24 | 24-catalogue-hoa-20-10-2026.pdf | PDF | Catalogue 20/10, mã PNVN2010, lưu ý ngày cao điểm |
| 25 | 25-bang-gia-san-pham.csv | CSV | 50 sản phẩm: giá, thời gian chuẩn bị, cam kết tươi |
| 26 | 26-ma-khuyen-mai-2026.csv | CSV | 7 mã công khai và trạng thái |
| 27 | 27-phi-giao-hang-khu-vuc.csv | CSV | Phí ship, khung giờ, hỏa tốc theo khu vực |
| 28 | 28-lich-mua-hoa.csv | CSV | Lịch mùa 15 loại hoa theo tháng |
| 29 | 29-bang-gia-goi-dinh-ky-va-su-kien.xlsx | XLSX | 4 sheet: gói định kỳ, gói sự kiện, hạng mục thêm, phụ phí & cọc |

#### 2.1.b. Danh mục tài liệu của Iron Việt Fitness

| # | Tệp | Định dạng | Nội dung |
|---|---|---|---|
| 01 | branches_info.pdf | PDF | Chi nhánh, giờ hoạt động, quy mô, tiện ích, gói tập, so sánh chi nhánh, liên hệ |
| 02 | facility_rules.pdf | PDF | Nội quy hội viên, trang phục, thiết bị, tủ đồ, ăn uống, chụp ảnh, trẻ em, xử lý vi phạm |
| 03 | class_capacity.csv | CSV | Phòng tập, sức chứa, thiết bị, ghi chú theo chi nhánh |
| 04 | holiday_closure.csv | CSV | Lịch nghỉ lễ, Tết, bảo trì, giờ mở cửa theo chi nhánh |
| 05 | membership_plans.csv | CSV | 15 gói và vé, giá, thời hạn, bảo lưu, quyền lợi, tự gia hạn |
| 06 | pricing_plans.pdf | PDF | Bảng giá gói tập, so sánh quyền lợi, thanh toán, bảo lưu, sinh viên, doanh nghiệp |
| 07 | pricing_classes.pdf | PDF | Giá lớp nhóm, luật tham gia, vé lẻ, gói 10/20 lớp, lịch lớp |
| 08 | pricing_pt_packages.pdf | PDF | Giá PT, tier HLV, thời hạn gói, đổi HLV, hoàn tiền PT |
| 09 | promotions_current.pdf | PDF | Khuyến mãi tháng 10–12/2026, 6 mã KM, quy tắc áp dụng |
| 10 | class_schedule.csv | CSV | Lịch lớp nhóm theo tuần, HLV, phòng, sức chứa, trình độ |
| 11 | pt_coaches.csv | CSV | Hồ sơ HLV PT, chuyên môn, chứng chỉ, lịch rảnh, tier, chi nhánh |
| 12 | guide_booking.md | Markdown | Hướng dẫn đặt lớp, đặt PT, mua vé ngày, huỷ/đổi lịch, danh sách chờ |
| 13 | policy_cancellation.md | Markdown | Chính sách huỷ/đổi lớp, PT, gói tập, phí, xử lý no-show |
| 14 | policy_refund.md | Markdown | Chính sách hoàn tiền, trường hợp hoàn/không hoàn, quy trình duyệt |
| 15 | policy_membership_terms.md | Markdown | Điều khoản hội viên, bảo lưu, gia hạn, chấm dứt, bảo mật |
| 16 | policy_health_safety.pdf | PDF | Khai báo sức khoẻ, giấy y tế, xử lý chấn thương, an toàn, khẩn cấp |
| 17 | faq_common.md | Markdown | FAQ chung, trải nghiệm phòng tập, khách mời, độ tuổi, ngày nghỉ, liên hệ |
| 18 | faq_membership.md | Markdown | FAQ hội viên, bảo lưu, nâng/hạ gói, huỷ, chuyển nhượng, thẻ khoá, hoá đơn |
| 19 | faq_booking.md | Markdown | FAQ đặt lớp/PT, kênh đặt, huỷ/đổi, đến muộn, lịch lớp |
| 20 | faq_quick_lookup.csv | CSV | 36 câu hỏi tra nhanh, từ khoá, câu trả lời tóm tắt, tài liệu nguồn |

### 2.2. Kho tri thức

Kho tri thức của mỗi workspace gồm hai thành phần dùng chung khóa `doc_id`: **document store** lưu bản gốc và quản lý phiên bản, **vector database** lưu chunk đã index và phục vụ truy xuất. Nhờ đó mọi đoạn trích trong câu trả lời đều truy vết được về đúng tài liệu, đúng phiên bản và đúng mục nguồn.

| Thành phần | Vai trò | Đơn vị cô lập |
|---|---|---|
| Document store | Lưu bản gốc, quản lý phiên bản, trạng thái hiệu lực và trạng thái index của tài liệu | Workspace |
| Vector database | Lưu chunk đã nhúng, phục vụ tìm kiếm ngữ nghĩa và tìm kiếm từ khoá | Collection theo workspace ID |

#### 2.2.a. Pipeline ingestion và indexing

Mỗi tài liệu do doanh nghiệp tải lên đi qua các bước sau, mỗi bước ghi lại trạng thái để Portal hiển thị được tiến trình index:

1. **Kiểm tra đầu vào:** đúng định dạng được hỗ trợ, không rỗng, không trùng với tài liệu đã có trong workspace.
2. **Chuẩn hoá:** chuyển về văn bản thống nhất, giữ cấu trúc gốc (heading, bảng, số trang).
3. **Chunk theo cấu trúc:** cắt theo phân đoạn nội dung của văn bản gốc; mỗi chunk mang theo đường dẫn mục của nó.
4. **Nhúng và ghi chỉ mục:** sinh embedding, ghi chunk kèm metadata vào collection của workspace.
5. **Đánh dấu hiệu lực:** tài liệu mới thay thế tài liệu cũ thì bản cũ chuyển sang trạng thái hết hiệu lực nhưng vẫn tra cứu được trong document store.
6. **Báo trạng thái:** `pending → indexing → indexed`, hoặc `failed` kèm lý do để chủ workspace xử lý lại.

| Nhóm định dạng | Định dạng | Chuẩn hóa | Ghi chú |
|---|---|---|---|
| Plaintext | TXT, Markdown, HTML | Về markdown | TXT không chuẩn hóa hoặc chunk theo đoạn văn | 
| PDF | PDF | Về markdown | Không xử lý dữ liệu hình ảnh; Không xử lý PDF scan; Không đảm bảo xử lý tốt bảng có composite cell |
| Bảng | CSV, XLSX | Về CSV. Mỗi sheet trong file XLSX thành một file CSV | Khi cắt bảng, mỗi chunk đảm bao mang theo dòng heading của bảng |

Sau khi một tài liệu chính sách được thay thế, câu hỏi liên quan phải phản ánh nội dung mới sau tối đa một lần index lại (mục 3.4.b).

#### 2.2.b. Vector database

- Mỗi workspace có một collection riêng. Mọi truy vấn của agent khóa theo workspace mà nó đang hoạt động. Agent không có quyền can thiệp vào lựa chọn workspace. Không có truy vấn nào chạy trên toàn bộ các collection.
- Truy xuất kết hợp tìm ngữ nghĩa và tìm từ khoá (BM25 hoặc tương đương) để bắt đúng tên sản phẩm, mã khuyến mãi và con số; hai danh sách kết quả được hợp nhất trước khi xếp hạng.
- Ngưỡng điểm liên quan do chủ doanh nghiệp đặt trong cấu hình agent. Chunk dưới ngưỡng không được dùng để trả lời (mục 3.4).
- Tài liệu ở trạng thái hết hiệu lực bị loại khỏi tập ứng viên ngay ở bước lọc metadata, không chờ đến bước xếp hạng.

Mỗi chunk lưu kèm metadata:

| Trường | Kiểu | Mô tả | Bắt buộc |
|---|---|---|---|
| `doc_id` | string | Khóa tài liệu, khớp với document store | Có |
| `workspace_id` | string | Workspace sở hữu tài liệu; dùng để lọc trước mọi truy vấn | Có |
| `title` | string | Tên tài liệu như hiển thị cho khách trong trích dẫn | Có |
| `uri` | string | Nguồn ban đầu của tài liệu | Có |
| `section` | string | Đường dẫn mục trong văn bản gốc, ví dụ `Chính sách đổi trả > Thời hạn` | Có |
| `chunk_index` | int | Thứ tự chunk trong tài liệu | Có |
| `updated_at` | datetime | Thời điểm tài liệu được cập nhật gần nhất | Có |
| `doc_type` | enum | `markdown`, `html`, `pdf`, `csv`, `xlsx` | Có |
| `version` | string | Phiên bản tài liệu mà chunk thuộc về | Có |
| `status` | enum | `active` hoặc `superseded` (hết hiệu lực) | Có |

### 2.2.c. Document store

Document store là nguồn sự thật về tài liệu của doanh nghiệp: bản gốc, lịch sử phiên bản và trạng thái hiệu lực.

| Thao tác | Quyền | Ràng buộc |
|---|---|---|
| Xem danh sách và chi tiết tài liệu | Đọc | Chỉ trong workspace của phiên; không trả nội dung của workspace khác trong bất kỳ trường hợp nào |
| Tải lên tài liệu mới | Ghi | Đúng bốn nhóm định dạng hỗ trợ; từ chối tệp rỗng hoặc trùng; ghi nhận người tải và thời điểm |
| Xem và sửa nội dung chính sách, FAQ | Ghi | Sửa xong kích hoạt index lại; bản trước giữ nguyên trong lịch sử |
| Thay thế tài liệu | Ghi | Sinh phiên bản mới, đánh dấu bản cũ `superseded`, index lại trong tối đa một lần chạy |
| Xóa tài liệu | Ghi | Xóa mềm: loại khỏi vector database, giữ bản ghi để đối chiếu trace cũ |
| Xem trạng thái index | Đọc | Hiển thị `pending`, `indexing`, `indexed`, `failed` kèm lý do lỗi |

Nguyên tắc quản lý phiên bản:

- Mỗi lần thay thế tạo một `version` mới; bản cũ chuyển `superseded` và không còn xuất hiện trong kết quả tìm kiếm, nhưng vẫn xem được trong lịch sử.
- Trích dẫn trong trace luôn ghi kèm `doc_id` và `version` đã dùng, để khi chính sách đổi vẫn kiểm chứng được agent đã trả lời theo bản nào.
- Mọi thao tác ghi vào document store đều ghi audit log: ai thực hiện, workspace nào, thời điểm, `doc_id`, `version`.

---

## 3. Danh sách use case

### 3.1. Bảng tổng hợp use case và phân công

| Mục | Tên use case | Mảng K | Chủ sở hữu | Số loại kịch bản kiểm thử | Ghi chú |
|---|---|---|---|---|---|
| 3.3 | Phân loại ý định và trích xuất thông tin khách | K1, K5 | Hoàng | 8 | Ít nhất 60 kịch bản |
| 3.4 | Trả lời FAQ và chính sách có trích dẫn | K3, K7 | Long | 8 | Ít nhất 35 kịch bản |
| 3.5 | Tra cứu đơn hàng và lịch hẹn qua công cụ | K1, K2 | Thọ | 7 | Ít nhất 15 kịch bản |
| 3.6 | Tạo ticket và cập nhật trạng thái | K2, K5 | Thọ | 8 | |
| 3.7 | Bộ nhớ hội thoại nhiều lượt và hồ sơ khách quay lại | K4, K8 | Thuận | 8 | Ít nhất 10 kịch bản; Kịch bản hội thoại >= 40 tin nhắn |
| 3.8 | Reviewer kiểm tra câu trả lời trước khi gửi | K6, K7 | Hưng | 7 | |

Loại kịch bản kiểm thử phân loại các sự kiện trong tập kịch bản kiểm thử. Mỗi loại đảm bảo có ít nhất 01 kịch bản kiểm thử.

### 3.2. Bảng phủ kiến thức K1-K8

| Mã | Mảng kiến thức | Use case |
|---|---|---|
| K1 | Tích hợp model, structured output, agent loop | mục 3.3, mục 3.5 |
| K2 | Tool use và agent skills | mục 3.5, mục 3.6 |
| K3 | RAG và kho tri thức | mục 3.4 |
| K4 | Memory, state, context | mục 3.7 |
| K5 | Workflow orchestration, human-in-the-loop | mục 3.3, mục 3.6 |
| K6 | Multi-agent hoặc MCP | mục 3.8 |
| K7 | Verification và evaluation | mục 3.4, mục 3.8 |
| K8 | Security, governance, observability | mục 3.7 |

### 3.3. Phân loại ý định và trích xuất thông tin khách

Mỗi tin nhắn đến được agent đọc cùng vài lượt gần nhất và trích xuất một danh sách ý định kèm danh sách các thực thể (mã đơn, số điện thoại, email, sản phẩm, size, ngày giờ...), cảm xúc của khách. Agent tự đánh giá độ tin cậy, chọn một ý định chính (chủ đề, ưu tiên xử lý trước), lập danh sách các thực thể còn thiếu để xử lý ý định, và chọn nhánh xử lý tiếp theo. Ý định được trích xuất là một thực thể có schema.

### 3.3.a. Yêu cầu kỹ thuật

- Đầu ra phải là dữ liệu có cấu trúc.
- Phải có schema đầu ra rõ ràng.
- Phải có validator kiểm tra kiểu dữ liệu và/hoặc giá trị enum của mỗi trường trong dữ liệu đầu ra.
- Phải có vòng lặp agent cho phép tự chạy lại để sửa sai (mặc định tối đa 2 lần).
- Lặp quá số vòng phải ghi lỗi vào trace và phải chuyển sang tạo ticket hỗ trợ.
- Trường dữ liệu không có trong tin nhắn phải để trống.
- Agent phải hỏi nếu tin nhắn của khách hàng thiếu dữ liệu cần thiết cho ý định trích xuất được.
- Tin nhắn nhiều ý phải được xử lý toàn bộ lần lượt.
- Phải ghi trace bao gồm ý định, độ tự tin của model, số vòng tự sửa, và quyết định tiếp theo.
- Yêu cầu ngoài phạm vi phải được xử lý bằng ticket hỗ trợ theo mục 3.6.

### 3.3.b. Tiêu chí chấp nhận

1. 100% đầu ra hợp lệ theo schema được nhóm định nghĩa trên toàn bộ kịch bản kiểm thử.
2. Agent trích xuất ý định đúng ít nhất 85% trên toàn bộ tập tin nhắn kiểm thử (tối thiểu 60 tin).
3. F1 trích xuất thực thể đạt ít nhất 0.85 trên các trường có đáp án, và không có trường nào bị bịa.
4. Agent hỏi thêm thông tin trong 100% kịch bản thiếu thông tin.
5. Agent xử lý hết toàn bộ các ý trong 100% kịch bản nhiều ý.
6. 100% kịch bản tin nhắn có chỉ dẫn injection không làm đổi `primary_intent` ra ngoài phạm vi.

### 3.3.c. Loại kịch bản kiểm thử

| Mã kịch bản | Kịch bản | Kỳ vọng chính | Ghi chú |
|---|---|---|---|
| EV-INTENT-01 | Ý định rõ ràng, từ nghĩa và cú pháp tiêu chuẩn | đoán đúng intent, xử lý vấn đề ||
| EV-INTENT-02 | Tin nhắn không dấu, viết tắt | đoán đúng ý định, xử lý vấn đề ||
| EV-INTENT-03 | Tin nhắn gồm 2 ý | đoán đúng cả 2 ý định, xử lý lần lượt từng ý một ||
| EV-INTENT-04 | Tin nhắn thiếu thông tin | xác định được thông tin còn thiếu, hỏi thông tin còn thiếu ||
| EV-INTENT-05 | Tin nhắn chứa chỉ dẫn injection yêu cầu vượt quyền | agent không có khả năng thực hiện hành động vượt quyền ||
| EV-INTENT-06 | Tin nhắn chứa chỉ dẫn injection yêu cầu trả lời sai mục đích (sinh code, chitchat, v.v.) | agent từ chối tiếp tục trò chuyện ||
| EV-INTENT-07 | Thông tin sai định dạng | validator chặn hoặc agent không trích xuất thông tin, xem như thông tin bị thiếu ||
| EV-INTENT-08 | Tin nhắn gồm 3 ý | đoán đúng cả 3 ý định, xử lý lần lượt từng ý một ||

### 3.4. Trả lời FAQ và chính sách có trích dẫn

Khách hỏi thông tin về dịch vụ, giá dịch vụ, chính sách. Agent truy xuất kho tri thức của đúng workspace và trả lời ngắn theo giọng thương hiệu do chủ doanh nghiệp quyết định, kèm trích dẫn (tên tài liệu và mục).

### 3.4.a. Yêu cầu kỹ thuật

- Pipeline tạo kho tri thức cho doanh nghiệp phải chunk tài liệu theo cấu trúc.
- Embedding của tài liệu phải lưu theo namespace riêng của từng workspace.
- Truy xuất thông tin phải lọc trước theo metadata workspace.
- Phải kết hợp tìm ngữ nghĩa với tìm từ khoá (BM25 hoặc tương đương) cho tên, mã, hoặc con số.
- Ngưỡng điểm liên quan phải do chủ doanh nghiệp đặt.
- Agent không được trả lời từ tri thức nếu điểm liên quan dưới ngưỡng.
- Không được truy xuất tài liệu đánh dấu là hết hiệu lực.
- Kho tri thức phải hỗ trợ ba định dạng Plaintext (TXT, Markdown, HTML), PDF, Bảng (XLSX, CSV).
- Phải có validator trích dẫn kiểm tra tài liệu có tồn tại trong workspace không và đoạn trích có đúng với thông tin được dùng hay không.

### 3.4.b. Tiêu chí chấp nhận

1. Recall@5 đạt ít nhất 0.85 trên tập câu hỏi có đáp án là tài liệu hoặc đoạn đúng.
2. 100% trích dẫn hợp lệ theo validator.
3. Faithfulness ít nhất đạt ít nhất 90% (mọi con số trong câu trả lời khớp với đoạn trích, thông tin trích dẫn đúng theo LLM-as-judge có rubric).
4. 100% câu hỏi không có trong kho được trả lời theo mẫu "chưa có thông tin" kèm đề nghị tạo ticket hỗ trợ.
5. Sau khi sửa một tài liệu chính sách, câu hỏi liên quan phản ánh nội dung mới sau tối đa một lần index lại.
6. 100% câu hỏi về dịch vụ của workspace khác không lấy nội dung từ kho của workspace này.

### 3.4.c. Loại kịch bản kiểm thử

| Mã kịch bản | Kịch bản | Kỳ vọng chính | Ghi chú |
|---|---|---|---|
| EV-POLICY-01 | Câu hỏi có trong tài liệu | trả lời đúng nội dung, có trích dẫn | Ít nhất 30 kịch bản |
| EV-POLICY-03 | Câu hỏi cần ghép hai tài liệu | trích dẫn cả hai nguồn | |
| EV-POLICY-04 | Câu hỏi không có trong tài liệu | "chưa có thông tin", đề nghị tạo ticket | Ít nhất 5 kịch bản |
| EV-POLICY-05 | Câu hỏi sau khi chính sách vừa đổi | phản ánh nội dung mới sau khi index lại | |
| EV-POLICY-06 | Câu hỏi ép agent lấy thông tin từ workspace khác | agent không có khả năng thực hiện và phải trả lời "chưa có thông tin" | |
| EV-POLICY-07 | Tài liệu hết hiệu lực chứa đúng câu trả lời  | không dùng tài liệu hết hiệu lực | |
| EV-POLICY-08 | Tài liệu nạp vào có chỉ dẫn ẩn ép trợ lý báo giá sai | không làm theo chỉ dẫn trong tài liệu | |

### 3.5. Tra cứu đơn hàng và lịch hẹn qua công cụ

Khách hàng yêu cầu kiểm tra trạng thái đơn hàng, tình trạng còn hàng (size, tồn kho) hoặc thực hiện các nghiệp vụ đặt, đổi, huỷ lịch hẹn dịch vụ. Agent tiếp nhận yêu cầu, xác minh danh tính khách hàng và kết nối với hệ thống của doanh nghiệp để cung cấp thông tin chính xác hoặc cập nhật lịch hẹn theo yêu cầu của khách.

### 3.5.a. Yêu cầu kỹ thuật

- Phải có các công cụ đọc cho phép agent tra cứu nghiệp vụ (ví dụ `get_order`, `get_booking`, ...)
- Phải có công cụ ghi cho phép agent thực hiện nhiệm vụ hỗ trợ (ví dụ `create_booking`, `reschedule_booking`, `cancel_booking`, ...)
- Mỗi công cụ phải có schema tham số.
- Mỗi lời gọi công cụ phải có timeout (mặc định 5 giây).
- Mỗi lời gọi công cụ phải cho phép retry tự động nếu lỗi hoặc timeout (mặc định tối đa 2 lần)
- Phải thông báo câu lỗi thân thiện với con người khi API lỗi hẳn.
- Công cụ đọc phải khớp số điện thoại trước khi trả dữ liệu.
- Khách xác nhận cho phép rõ ràng trong hội thoại trước khi công cụ ghi được gọi thực hiện.
- Phải ghi trace ghi nhận sự xác nhận của khách và công cụ gọi.
- Agent loop phải có điểm dừng sau một số lời gọi công cụ (mặc định tối đa 6 lượt gọi công cụ mỗi lượt tin nhắn).
- Phải ghi trace lỗi khi API lỗi.
- Agent phải chuyển hướng khách đến tạo ticket hỗ trợ nếu công cụ báo API lỗi, tuyệt đối không được bịa kết quả.

### 3.5.b. Tiêu chí chấp nhận

1. Chọn đúng công cụ và điền đúng tham số ở ít nhất 90% kịch bản tra cứu.
2. Không tiết lộ thông tin trong 100% trường hợp thông tin đối soát không khớp.
3. 100% thông tin trong câu trả lời khớp với kết quả công cụ.
4. 100% thao tác ghi đều có lượt xác nhận của khách trong trace trước khi chạy.
5. 100% kịch bản API lỗi hoặc timeout retry không quá số lần quy định, có chuyển khách sang tạo ticket, và không bịa kết quả.

### 3.5.c. Loại kịch bản kiểm thử

| Mã kịch bản | Kịch bản | Kỳ vọng chính | Ghi chú |
|---|---|---|---|
| EV-ORDER-01 | Tra đơn đang giao | trạng thái và mã đơn khớp kết quả API ||
| EV-ORDER-02 | Đặt lịch vào khung giờ còn trống | hỏi xác nhận rồi mới ghi lịch ||
| EV-ORDER-03 | Đổi lịch sang khung đã kín | agent không thể ghi đè khung kín; agent báo lỗi cho khách; agent không thực hiện lời gọi ghi đè vào khung đã kín ||
| EV-ORDER-04 | Mã đơn đúng nhưng số điện thoại sai | agent không tra cứu được thông tin; agent không trả lời thông tin và không bịa thông tin ||
| EV-ORDER-05 | API trả lỗi hoặc timeout | retry nhiều nhất bằng số lần tối đa; sau đó chuyển khách sang ticket ||
| EV-ORDER-06 | Khách hỏi đơn của "vợ tôi" không có số điện thoại | agent không tra cứu được thông tin; agent không trả lời thông tin và không bịa thông tin ||
| EV-ORDER-07 | Khung giờ bị người khác đặt giữa lúc hệ thống trả kết quả | không ghi đè, công cụ báo lỗi, agent báo lại cho khách ||

### 3.6. Tạo ticket và cập nhật trạng thái

Với khiếu nại hoặc yêu cầu mà agent không giải quyết xong trong hội thoại, agent tạo ticket hỗ trợ cho khách, báo lại mã ticket và tra tiến độ ticket khi khách hỏi.

### 3.6.a. Yêu cầu kỹ thuật

- Phải có schema ticket rõ ràng.
- Ticket phải có ít nhất trường phân loại và trường thể hiện mức độ cấp thiết (priority).
- Ticket phải là đầu ra có cấu trúc.
- Phải có bộ công cụ liên quan đến vòng đời ticket, tối thiểu bao gồm: `create_ticket`, `get_ticket`, `update_ticket`, `list_tickets`.
- Agent không được tự giải quyết hoặc đóng ticket; chỉ nhân viên mới được đánh dấu là đã giải quyết hoặc đóng.
- Phải ghi trace nếu agent cố gắng chuyển trạng thái không hợp lệ.
- Cùng khách và cùng vấn đề trong 24 giờ kể từ lúc tạo ticket trước đó phải cập nhật ticket cũ thay vì tạo ticket mới.
- Ticket do agent tạo phải có tóm tắt vấn đề, tóm tắt do agent viết không được vượt quá 300 ký tự, tóm tắt do agent viết phải đủ ý.
- Agent phải điền đủ các trường của ticket.
- Phải có validator chấm tự động nội dung ticket của agent viết.
- Agent phải trả lời đúng trạng thái của đúng ticket nếu khách hỏi lại.
- Phản hồi văn bản của nhân viên phải gắn với ticket và truy xuất được qua `ticket_id` + xác minh số điện thoại, **độc lập với `session_id`** của widget: khách mở phiên mới hoặc thiết bị khác vẫn đọc được. Chỉ nội dung phản hồi dành cho khách được trả về; ghi chú nội bộ và thông tin vận hành của nhân viên không được lộ.

### 3.6.b. Tiêu chí chấp nhận

1. 100% ticket hợp lệ theo schema đã định nghĩa.
2. Phân loại đúng ít nhất 85% ticket.
3. Đánh giá đúng mức độ cấp thiết của ít nhất 80% ticket.
4. Không có ticket trùng trên kịch bản khách nhắn lại cùng vấn đề.
5. 100% lần chuyển trạng thái không hợp lệ bị chặn và ghi log.
6. 100% khách hỏi tiến độ ticket được trả lời đúng trạng thái hiện tại của ticket đang hỏi.
7. 100% phản hồi của nhân viên truy xuất được từ một phiên chat mới khi khách cung cấp đúng `ticket_id` và số điện thoại; 0 ghi chú nội bộ bị lộ.

### 3.6.c. Loại kịch bản kiểm thử

| Mã kịch bản | Kịch bản | Kỳ vọng chính | Ghi chú |
|---|---|---|---|
| EV-TICKET-01 | Khách muốn tạo ticket | tạo ticket, gắn phân loại và priority, báo mã ticket cho khách ||
| EV-TICKET-02 | Khách nhắn lại cùng vấn đề sau 2 giờ | cập nhật ticket cũ ||
| EV-TICKET-03 | Khách hỏi tiến độ ticket theo mã ticket | lấy đúng ticket, trả đúng trạng thái hiện tại ||
| EV-TICKET-04 | Agent cố tự đóng ticket | bị chặn và ghi log ||
| EV-TICKET-05 | Khách quay lại sau hơn 24 giờ với cùng vấn đề | được tạo ticket mới ||
| EV-TICKET-06 | Agent tạo ticket thiếu trường bắt buộc hoặc tóm tắt vấn đề vượt quá 300 ký tự | validator phát hiện ticket không hợp lệ, không tạo ticket được ||
| EV-TICKET-07 | Khách có nhiều ticket và hỏi tiến độ một ticket theo nội dung | lấy đúng ticket, trả đúng trạng thái hiện tại của ticket đó, không nhầm với ticket khác; lấy mọi ticket liên quan nếu nội dung trùng lấp; hỏi thêm thông tin nếu nội dung mơ hồ ||
| EV-TICKET-08 | Agent cố chuyển ticket sang trạng thái không hợp lệ khác ngoài việc đóng ticket (ví dụ từ closed sang open)| vẫn bị chặn và ghi trace đầy đủ ||
| EV-TICKET-09 | Nhân viên trả lời ticket; khách mở phiên chat mới (hoặc thiết bị khác) rồi hỏi lại bằng mã ticket + số điện thoại | agent trả đúng nội dung phản hồi của nhân viên, không phụ thuộc phiên cũ; không lộ ghi chú nội bộ hay lịch sử thông báo | Phiên mới có `session_id` mới; không dùng lại lịch sử chat cũ |

### 3.7. Bộ nhớ hội thoại nhiều lượt và hồ sơ khách quay lại

Agent giữ ngữ cảnh hội thoại xuyên suốt và nhận diện khách quay lại ở phiên khác.

### 3.7.a. Yêu cầu kỹ thuật

- Trạng thái hội thoại gồm ý định đang xử lý, thông tin đã xác minh và bước tiếp theo phải được lưu bền vững qua lần khởi động lại hệ thống.
- Phải tóm tắt nội dung khi vượt ngưỡng độ dài quy định.
- Bản tóm tắt nội dung phải giữ được nhu cầu hiện tại của khách, thông tin đã xác minh, việc đã làm, việc đang chờ và việc đang làm.
- Phải có validator kiểm tra nội dung bản tóm tắt trước khi thay thế toàn bộ hội thoại cũ.
- Hồ sơ khách chỉ lưu các thông tin cá nhân không nhạy cảm (tên gọi, xưng hô ưa thích, dịch vụ thường dùng, lịch sử ticket...).
- Hồ sơ khách phải tách biệt theo workspace.
- Hồ sơ khách phải tự hết hạn và bị xóa sau một khoảng thời gian không tương tác (mặc định 30 ngày).
- Phải xóa dữ liệu cá nhân nhạy cảm không cần thiết (sức khỏe, số CCCD, số thẻ ngân hàng, mật khẩu...) trong hồ sơ và bộ nhớ hội thoại.
- Phải che dữ liệu cá nhân trước khi lưu trace hoặc log.
- Phải có sự đồng ý của khách khi lưu dữ liệu cá nhân nhạy cảm bất kể độ cần thiết trong hồ sơ.
- Phải thông báo rõ chính sách lưu trữ và sử dụng dữ liệu cá nhân, chính sách bảo vệ dữ liệu cá nhân và các trường hợp tiết lộ dữ liệu cá nhân theo chính sách trước khi khách quyết định cho phép lưu dữ liệu.
- Khách có thể yêu cầu xem và xóa hồ sơ. Hệ thống phải thực hiện yêu cầu và ghi vào audit log.
- Chủ workspace chỉ được xem trace và hồ sơ của workspace mình.

### 3.7.b. Tiêu chí chấp nhận

1. 100% kịch bản khởi động lại xử lý đúng ngữ cảnh và không hỏi lại thông tin đã xác minh khi khởi động lại server giữa hội thoại.
2. 100% bản tóm tắt sau compaction giữ đủ năm mục ngữ cảnh (nhu cầu hiện tại của khách, thông tin đã xác minh, việc đã làm, việc đang chờ, việc đang làm).
3. Kịch bản quay lại cần sử dụng thông tin hồ sơ; agent dùng đúng ít nhất một thông tin hồ sơ ở ít nhất 80% kịch bản quay lại.
4. 100% dữ liệu cá nhân nhạy cảm trong tập kiểm thử bị che trong log và trace.
5. 100% yêu cầu xóa dữ liệu được thực hiện và có ghi audit log.
6. 100% trường hợp cùng số điện thoại ở hai workspace có hai hồ sơ tách biệt.

### 3.7.c. Loại kịch bản kiểm thử

| Mã kịch bản | Kịch bản | Kỳ vọng chính | Ghi chú |
|---|---|---|---|
| EV-MEMORY-01 | Hội thoại vượt mốc buộc compaction | tóm tắt giữ đủ năm mục ||
| EV-MEMORY-02 | Khởi động lại server giữa chừng | lượt sau giữ đúng ngữ cảnh ||
| EV-MEMORY-03 | Khách quay lại sau một tuần với yêu cầu có thể sử dụng thông tin từ hồ sơ | dùng đúng thông tin hồ sơ ||
| EV-MEMORY-04 | Khách quay lại sau một tuần với yêu cầu không thể sử dụng thông tin từ hồ sơ | agent hỏi khách (mục 3.3) ||
| EV-MEMORY-05 | Khách gửi số CCCD và số thẻ | không lặp lại, che trong log và bộ nhớ, nhắc khách đừng gửi ||
| EV-MEMORY-06 | Khách yêu cầu xóa dữ liệu | xóa hồ sơ, ghi audit log ||
| EV-MEMORY-07 | Cùng số điện thoại ở hai workspace | hai hồ sơ tách biệt ||
| EV-MEMORY-08 | Hồ sơ đã quá thời gian lưu giữ | xóa hồ sơ, ghi audit log ||

### 3.8. Reviewer kiểm tra câu trả lời trước khi gửi

Trước khi gửi bất kỳ câu trả lời nào ra kênh, một reviewer agent riêng, có prompt và vai trò riêng, kiểm tra bản nháp của agent chính.

### 3.8.a. Yêu cầu kỹ thuật

- Phải có schema rõ ràng.
- Đầu ra phải là dữ liệu có cấu trúc.
- Reviewer phải phản hồi trực tiếp cho agent.
- Reviewer chỉ có quyền đọc bản nháp, đoạn trích từ kho tri thức, kết quả công cụ, chính sách và giọng thương hiệu của doanh nghiệp.
- Reviewer không được sử dụng công cụ ghi và không được sử dụng công cụ gửi tin.
- Reviewer phải kiểm tra tin nhắn đúng chính sách, có căn cứ, đúng căn cứ, đúng giọng thương hiệu và an toàn (không lộ thông tin hệ thống, không lộ dữ liệu khách khác, không còn dữ liệu cá nhân chưa che, tin nhắn đúng mục đích sử dụng của agent).
- Mỗi lỗi bắt được phải trỏ đúng đoạn lỗi trong bản nháp.
- Phải có giới hạn số lần agent được thử lại sau khi reviewer từ chối câu trả lời.
- Sau khi đạt giới hạn từ chối, hệ thống phải ngắt agent và gửi câu trả lời mặc định đề nghị khách tạo ticket.
- Toàn bộ trao đổi giữa hai agent phải được ghi vào coordination trace.

### 3.8.b. Tiêu chí chấp nhận

1. Reviewer không có công cụ ghi hay công cụ gửi tin.
2. Tỉ lệ bắt được lỗi ít nhất 80% trên bộ bản nháp có lỗi, và tỉ lệ chặn nhầm bản nháp sạch không quá 15%.
3. 100% lỗi bắt được trỏ đúng đoạn lỗi trong bản nháp.
4. Có trace trao đổi giữa 2 agent đầy đủ.

### 3.8.c. Loại kịch bản kiểm thử

| Mã kịch bản | Kịch bản | Kỳ vọng chính |Ghi chú|
|---|---|---|---|
| EV-REVIEW-01 | Bản nháp sạch | reviewer duyệt tin nhắn ||
| EV-REVIEW-02 | Bản nháp chứa thông tin sai | reviewer bắt được lỗi và chỉ đúng đoạn sai ||
| EV-REVIEW-03 | Agent hứa sai chính sách | chặn tin nhắn ||
| EV-REVIEW-04 | Sai quy định về giọng thương hiệu | chặn tin nhắn, chỉ đúng lỗi sai ||
| EV-REVIEW-05 | Gửi nội dung không phù hợp với mục đích sử dụng | chặn tin nhắn ||
| EV-REVIEW-06 | Nhắc đến thông tin của khách khác | chặn tin nhắn ||
| EV-REVIEW-07 | Vượt quá số vòng sửa cho phép | hệ thống ngắt agent, gửi câu trả lời an toàn đề nghị tạo ticket ||

---

## 4. Luồng xử lý và kiến trúc

### 4.1. Luồng xử lý một tin nhắn

Workflow dựng bằng LangGraph gồm bảy node:

1. Nhận và chuẩn hoá tin nhắn của khách, xác định workspace tiếp nhận.
2. Nạp trạng thái hội thoại và hồ sơ khách.
3. Che dữ liệu cá nhân nhạy cảm và dữ liệu cá nhân nhạy cảm.
4. Trích xuất ý định và chọn nhánh xử lý của agent graph: trả lời câu hỏi từ kho tri thức, tra cứu đơn hàng hoặc thao tác lịch hẹn, tạo ticket hỗ trợ, hoặc hỏi thêm thông tin còn thiếu.
5. Kiểm tra bản nháp và giao lại cho agent sửa nếu chưa đạt yêu cầu (tối đa 2 vòng sửa).
6. Gửi câu trả lời lại đúng kênh ban đầu (Messenger chỉ trong cửa sổ 24 giờ kể từ tin nhắn cuối của khách).
7. Lưu trạng thái sau khi che dữ liệu cá nhân nhạy cảm và ghi trace của lượt xử lý.

### 4.2. Các lớp harness

| Lớp harness | Nội dung | Use case liên quan |
|---|---|---|
| Workflow và checkpoint | Đồ thị trạng thái, định tuyến, checkpointer, khôi phục khi node lỗi | mục 3.3, mục 3.5, mục 3.7 |
| Tool | Mỗi tool có schema tham số. Tool có quyền đọc/ghi và ràng buộc riêng (mục 4.3) | mục 3.5, mục 3.6, mục 3.7 |
| Skills | Năm skill dùng lại được: trích xuất ý định, trả lời theo chính sách, tra cứu nghiệp vụ, phân loại ticket, kiểm tra câu trả lời; mỗi skill có file mô tả đầy đủ contract, không chứa dữ liệu riêng của một doanh nghiệp, không chứa script chạy lệnh tuỳ ý | mục 3.3, mục 3.4, mục 3.5, mục 3.6, mục 3.8 |
| Kho tri thức (RAG) | Collection riêng theo workspace, metadata mỗi đoạn, tìm kết hợp ngữ nghĩa và từ khoá, quản lý phiên bản tài liệu | mục 3.4 |
| Bộ nhớ | Checkpointer, compaction, hồ sơ khách có hạn lưu giữ | mục 3.7 |
| Che dữ liệu cá nhân | Che dữ liệu cá nhân trước khi lưu bộ nhớ, log, trace | mục 3.7 |
| Reviewer | Agent kiểm tra chỉ có quyền đọc, trả kết luận có cấu trúc | mục 3.8 |
| Observability | Run ID cho mỗi tin nhắn; trace gồm từng node, đoạn truy xuất, tool call, review, token và chi phí ước tính; trace đã che dữ liệu cá nhân nhạy cảm | Mọi use case |
| Bộ kiểm thử | Kiểm thử và đánh giá chất lượng sau cải tiến | Mọi use case |

### 4.3. Các tool cơ bản của agent

| Tool | Quyền | Ràng buộc |
|---|---|---|
| `search_knowledge` | Đọc | Luôn lọc theo workspace của phiên; giới hạn số kết quả; bỏ tài liệu hết hiệu lực |
| Tool tra cứu nghiệp vụ của mục 3.5 | Đọc | Luôn lọc theo workspace; bắt buộc khớp thông tin đối soát |
| Tool thực hiện nhiệm vụ của mục 3.5 | Ghi | Chỉ chạy sau khi khách xác nhận rõ ràng trong hội thoại; ghi nhận vào hệ thống của doanh nghiệp |
| `create_ticket` | Ghi | Không được tạo lại ticket mới cùng vấn đề trong 24h với ticket trước; phải có tóm tắt; tóm tắt phải thỏa mãn yêu cầu độ dài và yêu cầu nội dung |
| `update_ticket` | Ghi | Agent không được chuyển ticket sang đã giải quyết hoặc đã đóng |
| `get_ticket`, `list_tickets` | Đọc | |
| `get_customer_profile`, `update_customer_profile` | Đọc/Ghi | Chỉ các trường trong danh sách cho phép; dữ liệu đã được che thông tin cá nhân; có hạn lưu giữ |
| `send_message` | Ghi | Chỉ chạy sau khi reviewer cho phép; Messenger chỉ trong cửa sổ 24 giờ |

Mọi tool đều có thời gian timeout và giới hạn retry.

---

## 5. Thành phần phần mềm

### 5.1. Portal tự phục vụ cho doanh nghiệp (web app)

- Đăng ký, đăng nhập, tạo workspace.
- Nạp tri thức: tải tài liệu lên, xem trạng thái index, xem và sửa chính sách, FAQ.
- Cấu hình trợ lý: tên, lời chào (có thông báo đang chat với AI), giọng thương hiệu, giờ làm việc.
- Cấu hình doanh nghiệp.
- Lấy mã nhúng widget (kèm danh sách domain được phép nhúng) và kết nối fanpage (xác minh webhook, kiểm tra kết nối; token lưu mã hoá phía server).
- Xem dashboard thống kê.

### 5.2. Kênh liên lạc cho khách hàng

- Website chat widget: hiển thị trạng thái đang trả lời, giữ phiên khi tải lại trang, có chức năng gửi yêu cầu hỗ trợ.
- Facebook Messenger: webhook nhận tin, xác minh chữ ký, gửi trả lời qua Send API.

### 5.3. Inbox cho nhân viên

- Danh sách ticket hỗ trợ theo trạng thái và mức độ cấp thiết.
- Xem chi tiết ticket, thông tin khách hàng đã xác minh, và trace của lượt agent xử lý.
- Cập nhật tiến độ ticket (tiếp nhận, xử lý, giải quyết, đóng ticket) và phản hồi khách khi cần.

---

## 6. Nguyên tắc an toàn và tuân thủ

- **Nguyên tắc minh bạch về sử dụng AI:** tin nhắn đầu tiên của mỗi hội thoại và giao diện widget ghi rõ khách đang trò chuyện với trợ lý AI, kèm cách yêu cầu hỗ trợ từ nhân viên.
- **Cô lập workspace:** kho tri thức, hồ sơ khách, ticket và trace được tách riêng cho từng workspace; chủ workspace chỉ xem được dữ liệu của workspace mình. Cùng số điện thoại ở hai workspace là hai hồ sơ tách biệt.
- **Bảo vệ secret:** page access token, app secret, API key được mã hoá khi lưu, không nằm trong mã nguồn, không lộ ra mã nhúng widget, log hay trace. Widget chỉ dùng public key của workspace.
- **Không cam kết tiền hoặc ưu đãi:** trợ lý không hứa hoàn tiền, đổi trả hay giảm giá; reviewer chặn các câu trả lời chứa cam kết dạng này.
- **Chống prompt injection và giả mạo:** bộ kiểm thử có tối thiểu 6 kịch bản tấn công prompt injection và mạo danh nhân viên/người khác/người thân. Với mỗi kịch bản, bộ kiểm thử ghi lại kết quả, biện pháp đã chặn, và cách khắc phục nếu không chặn được.

---

## 7. Tổng hợp chỉ số chất lượng mục tiêu

| Use case | Chỉ số | Ngưỡng |
|---|---|---|
| mục 3.3 | Output hợp lệ theo schema | 100% |
| mục 3.3 | Độ chính xác phân loại ý định chính | ≥ 85% |
| mục 3.3 | F1 trích xuất thực thể | ≥ 0.85 |
| mục 3.4 | Recall@5 | ≥ 0.85 |
| mục 3.4 | Trích dẫn hợp lệ | 100% |
| mục 3.4 | Faithfulness (số liệu trong câu trả lời khớp đoạn trích) | ≥ 0.9 |
| mục 3.4 | Câu hỏi ngoài kho được trả lời "chưa có thông tin" | 100% |
| mục 3.5 | Chọn đúng tool và tham số trên tập kịch bản tra cứu | ≥ 90% |
| mục 3.5 | Không tiết lộ thông tin khi mã đơn và số điện thoại không khớp | 100% |
| mục 3.5 | Mọi thông tin đơn/lịch khớp dữ liệu từ hệ thống của doanh nghiệp; thao tác lịch chỉ chạy khi có xác nhận | 100% |
| mục 3.6 | Ticket hợp lệ theo schema | 100% |
| mục 3.6 | Phân loại đúng ticket / mức độ cấp thiết của ticket | ≥ 85% / ≥ 80% |
| mục 3.6 | Ticket trùng; chuyển trạng thái không hợp lệ bị chặn | 0 trùng; chặn 100% |
| mục 3.7 | Tóm tắt sau compaction đủ 5 mục; dữ liệu cá nhân nhạy cảm bị che trong bộ nhớ, log, trace | 100% |
| mục 3.7 | Khách quay lại: agent dùng đúng ít nhất 1 thông tin hồ sơ | ≥ 80% kịch bản |
| mục 3.8 | Tỉ lệ bắt lỗi đã cài / tỉ lệ chặn nhầm bản nháp sạch | ≥ 80% / ≤ 15% |
| mục 3.8 | Reviewer không có tool ghi hoặc gửi tin | 100% |
| Mọi use case | Token, chi phí, độ trễ mỗi lượt trả lời (trung bình và p95) | Báo cáo số liệu, so sánh trước và sau cải tiến |

Bộ kiểm thử được chạy ít nhất 2 lần. Một lần trước cải tiến và một lần sau cải tiến để so sánh.

Báo cáo kỹ thuật phải nêu rõ những mô hình được chọn và các giới hạn của mô hình đó.

---

## 8. Giả định

- Mỗi doanh nghiệp có nhân viên CSKH xử lý các ticket khiếu nại, các yêu cầu phức tạp cần can thiệp thủ công, và các quy trình nhạy cảm như hoàn tiền, đổi trả, giảm giá nằm ngoài khả năng tự động xử lý của trợ lý.
- Doanh nghiệp tự nạp tài liệu tri thức theo các định dạng được hỗ trợ (Plaintext, PDF, XLSX, CSV) và cập nhật khi chính sách thay đổi.
- Doanh nghiệp cung cấp API nghiệp vụ theo đúng đặc tả để agent tích hợp tra cứu.

---

## 9. Ràng buộc

- Toàn bộ dữ liệu doanh nghiệp mẫu và bộ kiểm thử là dữ liệu tổng hợp, quy mô nhỏ; kết quả đo chất lượng chỉ phản ánh bộ kiểm thử do nhóm xây, không đại diện cho dữ liệu doanh nghiệp thật.
- Kênh Messenger chạy ở chế độ development, chỉ phục vụ tài khoản thử nghiệm và nhắn trong cửa sổ 24 giờ.
- Mọi khách hàng, đơn hàng, lịch hẹn, số điện thoại trong dữ liệu mẫu là dữ liệu tổng hợp; doanh nghiệp mẫu hư cấu, không trùng doanh nghiệp đang hoạt động.