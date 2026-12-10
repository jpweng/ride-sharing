variable "aws_region" {
  description = "AWS region to deploy into."
  type        = string
  default     = "eu-north-1" # Stockholm, where the AWS project lives
}

variable "project" {
  description = "Name prefix for all resources."
  type        = string
  default     = "ride-sharing"
}

variable "domain_name" {
  description = "Domain for the app, e.g. rideandrail.ch. Terraform creates its Route 53 hosted zone; set the name_servers output as its nameservers at the registrar. The apex and www get A records for the server; www redirects to the apex. Empty: plain HTTP on the server's IP. Set: Caddy gets Let's Encrypt certificates and serves HTTPS."
  type        = string
  default     = ""
}

variable "alert_email" {
  description = "Email address for the alerts: the site is down (monitoring.tf), an outside service keeps failing (upstream_alarms.tf). Empty: no monitoring. AWS first emails a confirmation link that must be clicked."
  type        = string
  default     = ""
}

variable "instance_type" {
  description = "EC2 instance type. Must be arm64 (Graviton): CI builds arm64 images. Changing it stops and starts the server (a minute or two offline); it isn't replaced."
  type        = string
  # 2 vCPU (burstable), 4 GiB RAM: the app, Caddy, OSRM (its ~1 GB of Swiss
  # routing data memory-mapped, see routing/) and the place search (Photon,
  # see places/: about 450 MB of its own and as much page cache for its
  # index). A t4g.small's 2 GiB hold the first three only.
  default = "t4g.medium"
}

variable "data_volume_size_gb" {
  description = "Size of the EBS volume holding the SQLite database and Caddy's certificates."
  type        = number
  default     = 4
}

variable "log_retention_days" {
  description = "CloudWatch log retention for container logs."
  type        = number
  default     = 14
}

variable "email_from_local_part" {
  description = "Sign-in emails are sent from <this>@<domain_name> through Amazon SES (email.tf)."
  type        = string
  default     = "no-reply"
}

variable "ses_sandbox_test_recipients" {
  description = "While SES is in sandbox mode, it only delivers to verified addresses: these are verified (each gets a confirmation link from AWS) so sign-in can be tested. Not needed once production access is granted."
  type        = list(string)
  default     = []
}
