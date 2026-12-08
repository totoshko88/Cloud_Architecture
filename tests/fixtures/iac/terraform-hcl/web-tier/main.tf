resource "aws_lb" "web" {
  name            = "web"
  internal        = false
  subnets         = [aws_subnet.app.id, aws_subnet.data.id]
  security_groups = [aws_security_group.web.id]
}

resource "aws_lb_target_group" "web" {
  port     = 80
  protocol = "HTTP"
  vpc_id   = aws_vpc.main.id
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.web.arn
  port              = 80
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.web.arn
  }
}

resource "aws_lb_target_group_attachment" "web" {
  target_group_arn = aws_lb_target_group.web.arn
  target_id        = aws_instance.web.id
  port             = 80
}

resource "aws_instance" "web" {
  ami                    = data.aws_ami.base.id
  instance_type          = "t3.micro"
  subnet_id              = aws_subnet.app.id
  vpc_security_group_ids = [aws_security_group.web.id]
  tags                   = { Name = "web", Tier = "app" }
}

resource "aws_db_subnet_group" "main" {
  name       = "main"
  subnet_ids = [aws_subnet.data.id]
}

resource "aws_db_instance" "main" {
  engine               = "postgres"
  username             = "app"
  password             = var.db_password
  db_subnet_group_name = aws_db_subnet_group.main.name
}

resource "aws_s3_bucket" "assets" {
  bucket = "example-assets"
}

resource "aws_sqs_queue" "jobs" {
  name = "jobs"
}

resource "aws_iam_role" "worker" {
  name = "worker"
}

resource "aws_dynamodb_table" "sessions" {
  name = "sessions"
}

resource "aws_lambda_function" "worker" {
  function_name = "worker"
  runtime       = "python3.12"
  role          = aws_iam_role.worker.arn
  environment {
    variables = {
      BUCKET = aws_s3_bucket.assets.bucket
      DB     = aws_db_instance.main.address
      TABLE  = aws_dynamodb_table.sessions.name
    }
  }
}

resource "aws_lambda_event_source_mapping" "jobs" {
  event_source_arn = aws_sqs_queue.jobs.arn
  function_name    = aws_lambda_function.worker.arn
  batch_size       = 10
}

resource "aws_cloudfront_distribution" "cdn" {
  enabled = true
  origin {
    domain_name = aws_lb.web.dns_name
    origin_id   = "web"
  }
}

resource "aws_route53_zone" "main" {
  name = "example.com"
}

resource "aws_route53_record" "www" {
  zone_id = aws_route53_zone.main.zone_id
  name    = "www.example.com"
  type    = "A"
  alias {
    name = aws_cloudfront_distribution.cdn.domain_name
  }
}

module "extra" {
  source = "git::https://user:HclModuleSourceToken0102@example.com/mod.git"
  vpc    = aws_vpc.main.id
}
