variable "n" { default = 2 }
locals { queues = ["orders", "refunds"] }

resource "aws_vpc" "main" {}

resource "aws_subnet" "private" {
  count  = 2
  vpc_id = aws_vpc.main.id
}

resource "aws_instance" "web" {
  count     = 2
  subnet_id = aws_subnet.private[count.index].id
}

resource "aws_instance" "bastion" {
  subnet_id = aws_subnet.private[1].id
}

resource "aws_sqs_queue" "q" {
  for_each = { orders = 1, refunds = 2 }
  name     = each.key
}

resource "aws_s3_bucket" "data" {
  for_each = { "logs.archive" = {} }
}

resource "aws_lambda_function" "handler" {
  for_each = toset(["orders"])
  environment {
    variables = { QUEUE = aws_sqs_queue.q["orders"].url, K = each.key }
  }
}

resource "aws_s3_bucket" "dyn" {
  count = var.n
}

resource "aws_s3_bucket" "off" {
  count = 0
}

resource "aws_security_group" "g" {
  dynamic "ingress" {
    for_each = [for rule_item in var.rules : rule_item]
    content {
      description = ingress.value.description
      cidr_blocks = [aws_vpc.main.cidr_block]
    }
  }
}

module "svc" {
  count  = 2
  source = "./svc"
}

resource "aws_instance" "uses_module" {
  subnet_id = module.svc[0].subnet_id
  ami       = aws_missing_thing.x.id
}
