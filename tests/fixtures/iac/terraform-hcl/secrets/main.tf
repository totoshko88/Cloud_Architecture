resource "aws_db_instance" "main" {
  password = "HclLeakCanary-Db-Password-0201"
  username = "admin"
  tags = {
    owner       = "data"
    DB_PASSWORD = "HclLeakCanary-Tag-Password-0202"
    note        = "password=HclLeakCanary-Inline-Tag-0203"
    build       = "eyJhbGciOiJIUzI1NiJ9.eyJMZWFrQ2FuYXJ5IjoiMDIwNCJ9.c2lnbmF0dXJl"
    Dyn         = "x-${var.leak}"
  }
}

resource "aws_secretsmanager_secret_version" "api" {
  secret_id     = "arn:aws:secretsmanager:us-east-1:111122223333:secret:api-AbCdEf"
  secret_string = jsonencode({ token = "HclLeakCanary-Secret-String-0205" })
}

resource "aws_lambda_function" "fn" {
  function_name = "fn"
  environment {
    variables = {
      API_KEY = "HclLeakCanary-Env-Api-Key-0206"
      DEBUG   = "HclLeakCanary-Unmarked-Env-0207"
    }
  }
  tags = { api_token = "HclLeakCanary-Tag-Token-0208", team = "payments" }
  depends_on = [aws_db_instance.main]
}

resource "aws_instance" "boot" {
  user_data = <<-EOT
    #!/bin/bash
    export TOKEN=HclLeakCanary-UserData-0209
  EOT
}

resource "aws_iam_access_key" "ci" {
  user = "ci"
}

resource "random_password" "db" {
  length = 16
}

output "tok" {
  value     = "HclLeakCanary-Output-0210"
  sensitive = true
}

provider "aws" {
  access_key = "AKIAIOSFODNN7EXAMPLE"
  secret_key = "HclLeakCanary-Provider-Secret-0211"
}
