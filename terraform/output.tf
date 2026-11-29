output "public_ip" {
  value = aws_instance.app.public_ip
}

output "urls" {
  value = {
    agent          = "http://${aws_instance.app.public_ip}:8000"
    control_center = "http://${aws_instance.app.public_ip}:8000/ui"
  }
}
