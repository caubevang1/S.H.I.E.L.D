# Hạ tầng AWS cho Day 2

[Template CloudFormation](demo-foundation.yml) dựng nền cho demo tại Singapore theo [mục 09](../../TrustPay-Docs/09.%20Deployment%20infrastructure.md). Stack gồm một EC2 Ubuntu 24.04 LTS `c7i-flex.large`, VPC/subnet riêng, một Elastic IP, hai ổ gp3 mã hóa và bucket S3 private. Cấu hình mặc định khóa toàn bộ inbound. Session Manager kết nối qua HTTPS outbound.

## Kiểm tra trước khi cấp

- Dùng phiên AWS của operator có MFA. Billing xác nhận **Free plan** và EC2 Console hiển thị **Free tier eligible** cho `c7i-flex.large`. Dùng Ubuntu Server 24.04 LTS x86_64. [EC2 Free Tier](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-free-tier-usage.html).
- Dùng mức khởi điểm **20 GiB root + 20 GiB data**. Giá tham chiếu Linux trong Console là **0,09778 USD/giờ**, cộng **0,005 USD/giờ** cho một Elastic IP. Với 360 giờ chạy liên tục, hai khoản này khoảng **37,00 USD** trước credit, EBS, S3 và lưu lượng. Đối chiếu tổng chi trước khi thực thi change set. EBS và Elastic IP vẫn tích lũy chi phí khi EC2 dừng. [AWS Pricing Calculator](https://calculator.aws/) · [Giá IPv4 công khai](https://aws.amazon.com/vpc/pricing/).
- Chọn một AZ khả dụng tại Singapore có `c7i-flex.large`. Lấy AMI ID từ SSM Parameter Store ở Singapore và pin ID đã kiểm. Canonical dùng parameter bên dưới cho Ubuntu 24.04 LTS amd64. Kiểm AMI thuộc Canonical, trạng thái Available, root device `/dev/sda1` và SSM Agent được cài sẵn. [Canonical Ubuntu AMI](https://documentation.ubuntu.com/aws/aws-how-to/instances/build-cloudformation-templates/) · [SSM Agent trên Ubuntu](https://docs.aws.amazon.com/systems-manager/latest/userguide/agent-install-ubuntu-64-snap.html).

Mở **CloudShell** từ thanh trên cùng của AWS Console để chạy hai lệnh chỉ đọc bên dưới. Kết quả đầu là AMI ID. Kết quả thứ hai là danh sách AZ để chọn.

```sh
aws ssm get-parameter --region ap-southeast-1 \
  --name /aws/service/canonical/ubuntu/server/noble/stable/current/amd64/hvm/ebs-gp3/ami-id \
  --query 'Parameter.Value' --output text
aws ec2 describe-instance-type-offerings --region ap-southeast-1 \
  --location-type availability-zone --filters Name=instance-type,Values=c7i-flex.large \
  --query 'InstanceTypeOfferings[].Location' --output text
```

## Cấp tài nguyên nền

1. Trong CloudFormation, chọn region **Asia Pacific (Singapore)** rồi vào **Create stack → With new resources (standard)**. Chọn **Upload a template file** và tải `demo-foundation.yml` lên.
2. Đặt tên stack `trustpay-demo`. Điền `UbuntuAmiId`, `AvailabilityZone` và dung lượng đã đối chiếu. Giữ `WebIngress=disabled`. Gắn các tag `Project=TrustPay`, `Environment=demo`, `Owner` và `ExpiresOn` theo inventory. Xác nhận mục IAM để CloudFormation tạo role EC2 và instance profile.
3. Trong **Review and create**, chọn **Create change set**. Kiểm danh sách thay đổi và chi phí đã duyệt, sau đó chọn **Execute change set** để tạo tài nguyên. [Tạo stack trong AWS Console](https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/cfn-console-create-stack.html).

Sau khi stack hiện `CREATE_COMPLETE`, đối chiếu EC2, Elastic IP, ổ gp3 đã mã hóa và bucket private với **Outputs**. Dùng `InstanceId` để tìm máy trong **EC2 → Instances → Connect → Session Manager → Connect**. Xác nhận vào được shell qua SSM và security group có 0 inbound rule. Lưu ID tài nguyên và kết quả kiểm đã lọc trong inventory M1-08. [Mở phiên Session Manager](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-sessions-start.html).

## Điều kiện trước smoke HTTPS M2

- Bootstrap host qua SSM theo mục 09. Cấu hình nguồn package qua HTTPS, cài Docker Compose và AWS CLI, gắn ổ data đúng ID và UUID, chặn Docker khởi động khi mount sai và kiểm chặn metadata từ container. Template cấp ổ data ở trạng thái chưa format và giữ dữ liệu qua thay đổi host.
- Xác nhận quyền GHCR chỉ đọc và pull image theo digest. Chuẩn bị Caddy và ingress ở chế độ bảo trì. Trỏ bản ghi DNS `A` của hostname đã chốt tới Elastic IP rồi dùng change set bật `WebIngress=enabled`. Kiểm TLS, cookie, CSRF và các route nội bộ theo Day 2 §6. Giữ provider live ở trạng thái tắt theo tài liệu Day 2.
- Host có quyền upload vào `daily/` và `pre-migration/`. Restore operator dùng danh tính riêng. Bucket tự hết hạn object trong `daily/` sau 7 ngày. Xử lý `pre-migration/` theo lịch đã duyệt.

## Khi đóng demo

Đóng ingress theo mục 09. Trước khi xóa hoặc thay stack có dữ liệu, kiểm change set và kế hoạch backup/restore. CloudFormation giữ ổ data và bucket nếu stack đã tạo thành công. Ghi lại ID và dọn các tài nguyên giữ lại khi đến hạn purge để kết thúc chi phí lưu trữ. Root disk được đặt xóa khi instance bị terminate. Tags thời hạn dùng cho inventory.
