variable "aws_region" {
  type    = string
  default = "us-east-1"
}
 
variable "project_name" {
  type    = string
  default = "costwatch"
}
 
variable "instance_type" {
  type    = string
  default = "t3.micro"
}
 
variable "key_name" {
  type = string
}
 
variable "allowed_cidr" {
  type        = string
  description = "Your public IP in CIDR notation (e.g. 203.0.113.10/32)"
}
 
variable "repo_url" {
  type = string
}
 
variable "docker_image" {
  type = string
}
 
variable "ssm_groq_param" {
  type    = string
  default = "/costwatch/groq_api_key"
}

variable "cost_source" {
  type        = string
  default     = "mock"
  description = "mock/demo = sample data, aws = real Cost Explorer data"
}

variable "compose_file" {
  type        = string
  default     = "docker-compose.aws.yml"
  description = "Docker Compose file used on the EC2 instance"
}

variable "dashboard_data_mode" {
  type        = string
  default     = "snapshot"
  description = "Control Center data mode: snapshot (single container) or live"
}
