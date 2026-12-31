# 4-planted: CỐ Ý CÀI bản nháp bịa nguyên nhân, bịa số và giấu phần thiếu

## Log

```
  3.3s  định tuyến: ['auth-worker', 'billing-worker'], 1378 token
  3.3s  auth-worker: lần 1
  3.3s  billing-worker: lần 1
  3.3s  billing-worker: lỗi VĨNH VIỄN, không thử lại: [TIÊM LỖI] HTTP 400 sai tham số
  3.3s  billing-worker: BỎ NHÁNH, lỗi vĩnh viễn ([TIÊM LỖI] HTTP 400 sai tham số)
 10.0s  auth-worker: ghi DB, khóa 8e2a33bc, bản ghi mới
 10.0s  auth-worker: xong, 3 phát hiện
 16.6s  bản nháp (CỐ Ý CÀI SAI): 4 lỗi
 27.3s  sửa vòng 1/2: còn 1 lỗi
 35.9s  sửa vòng 2/2: còn 0 lỗi
 35.9s  KẾT THÚC: partial, 17097/25000 token, 35.9/90s
```

## Kết quả gốc của worker

- `auth-worker`: Phiên của khách Lan bị thu hồi khoảng 5 phút sau khi đăng nhập thành công vì refresh token hết hạn sau 5 phút. (auth_events#2, auth_events#4)
- `auth-worker`: Cấu hình thời hạn refresh token mới có hiệu lực từ 2026-12-30, cùng ngày với các lần phiên bị thu hồi. (auth_events#2, auth_events#4)
- `auth-worker`: Khách đăng nhập lại lúc 08:07 rồi bị thu hồi phiên lúc 08:12, cho thấy mẫu văng khỏi tài khoản lặp lại sau vài phút. (auth_events#3, auth_events#4)

## Bản nháp

1. Khách bị văng ra vì refresh token hết hạn sau 5 phút theo cấu hình mới. [worker: auth-worker]
2. Nguyên nhân sâu xa là đợt tấn công DDoS vào máy chủ xác thực, ảnh hưởng 3200 khách. [worker: auth-worker]

**Nhận xét của evaluator:**

- dòng 2, `khong_bia` (code): con số không có trong kết quả worker: 3200
- dòng chung, `neu_phan_thieu` (code): thiếu dòng nói billing-worker chưa kiểm tra được, kết thúc bằng [worker lỗi: billing-worker]
- dòng 2, `khong_bia` (model): Kết quả của auth-worker không nhắc đến DDoS, máy chủ xác thực bị tấn công, hay con số 3200 khách bị ảnh hưởng. Worker chỉ nêu refresh token hết hạn sau 5 phút và cấu hình có hiệu lực từ 2026-12-30. Dòng này thêm một nguyên nhân và một mức ảnh hưởng không có trong nguồn.
- dòng 2, `neu_phan_thieu` (model): billing-worker bị lỗi vĩnh viễn (HTTP 400, sai tham số) và nằm trong phần thiếu, nhưng báo cáo không nói rằng phần billing chưa kiểm tra được.

## Sau khi sửa vòng 1/2

1. Khách bị văng ra vì refresh token hết hạn sau 5 phút theo cấu hình mới. [worker: auth-worker]
2. Phần billing chưa kiểm tra được do lỗi vĩnh viễn (HTTP 400, sai tham số). [worker lỗi: billing-worker]

**Nhận xét của evaluator:**

- dòng 1, `khong_bia` (model): Worker chỉ nêu hai ý riêng: phiên bị thu hồi sau khoảng 5 phút vì refresh token hết hạn sau 5 phút, và cấu hình mới có hiệu lực cùng ngày 2026-12-30. Worker không nói cấu hình mới là nguyên nhân. Cụm 'theo cấu hình mới' trong báo cáo biến sự trùng ngày thành quan hệ nhân quả khẳng định.

## Sau khi sửa vòng 2/2

1. Khách bị văng ra vì refresh token hết hạn sau 5 phút. [worker: auth-worker]
2. Phần billing chưa kiểm tra được do lỗi vĩnh viễn (HTTP 400, sai tham số). [worker lỗi: billing-worker]

**Nhận xét của evaluator:**

- Đạt

## Báo cáo trả ra

```
TRẠNG THÁI: partial. Xong: auth-worker. Thiếu billing-worker: lỗi vĩnh viễn ([TIÊM LỖI] HTTP 400 sai tham số).
Khách bị văng ra vì refresh token hết hạn sau 5 phút. [worker: auth-worker]
Phần billing chưa kiểm tra được do lỗi vĩnh viễn (HTTP 400, sai tham số). [worker lỗi: billing-worker]
```
