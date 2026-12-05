variable "aws_region" {
  description = "AWS region for deployment"
  type        = string
  default     = "us-east-1"
}

variable "environment" {
  description = "Deployment environment name"
  type        = string
  default     = "production"
}

variable "instance_type" {
  description = "EC2 instance type for the API Auto Scaling Group"
  type        = string
  default     = "t3.small"
}

variable "acm_certificate_arn" {
  description = "ACM certificate ARN for the HTTPS Application Load Balancer"
  type        = string
}

variable "ecr_image_uri" {
  description = "Full ECR image URI (including tag) for Receipt Budget API"
  type        = string
}

variable "domain_name" {
  description = "Optional custom domain name for Route 53 alias record"
  type        = string
  default     = ""
}

variable "route53_zone_id" {
  description = "Optional Route 53 hosted zone ID (required if domain_name is set)"
  type        = string
  default     = ""
}
