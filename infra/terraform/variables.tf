variable "project" {
  description = "Prefijo de nombres de los recursos"
  type        = string
  default     = "centro-control"
}

variable "docker_host" {
  description = "Host Docker (local por defecto; p. ej. ssh://usuario@servidor para uno remoto). En Windows: npipe:////./pipe/docker_engine"
  type        = string
  default     = "unix:///var/run/docker.sock"
}

variable "app_image" {
  description = "Imagen publicada a desplegar (ghcr.io/usuario/repo:tag). Vacío = construir desde el Dockerfile local"
  type        = string
  default     = ""
}

variable "data_mode" {
  description = "live (APIs públicas) o demo (simulador)"
  type        = string
  default     = "live"
  validation {
    condition     = contains(["live", "demo"], var.data_mode)
    error_message = "data_mode debe ser live o demo."
  }
}

variable "llm_mode" {
  description = "auto, claude u offline"
  type        = string
  default     = "auto"
}

variable "anthropic_api_key" {
  description = "Clave de la API de Anthropic (opcional). Pásala con TF_VAR_anthropic_api_key, nunca en el repositorio"
  type        = string
  default     = ""
  sensitive   = true
}

variable "grafana_admin_password" {
  description = "Contraseña del administrador de Grafana. Pásala con TF_VAR_grafana_admin_password"
  type        = string
  sensitive   = true
}

variable "app_port" {
  type    = number
  default = 8000
}

variable "prometheus_port" {
  type    = number
  default = 9390
}

variable "grafana_port" {
  type    = number
  default = 3300
}
