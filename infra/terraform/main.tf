# Despliegue declarativo de la pila (app + Prometheus + Grafana) sobre un host Docker.
# Equivale a docker-compose.yml, pero gestionado como infraestructura como código:
#   terraform init && terraform apply
# El host Docker puede ser local o remoto (docker_host = "ssh://usuario@servidor").

terraform {
  required_version = ">= 1.6"
  required_providers {
    docker = {
      source  = "kreuzwerker/docker"
      version = "~> 3.6"
    }
  }
}

provider "docker" {
  host = var.docker_host
}

locals {
  repo_root  = abspath("${path.module}/../..")
  monitoring = "${local.repo_root}/monitoring"
}

resource "docker_network" "cc" {
  name = "${var.project}-net"
}

resource "docker_volume" "app_data" { name = "${var.project}-app-data" }
resource "docker_volume" "prom_data" { name = "${var.project}-prom-data" }
resource "docker_volume" "grafana_data" { name = "${var.project}-grafana-data" }

# --------------------------------------------------------------------------- aplicación
# Si var.app_image está vacío se construye la imagen desde el Dockerfile del repositorio;
# en otro caso se usa la publicada por el workflow de CD (ghcr.io/<usuario>/<repo>:<tag>).
resource "docker_image" "app" {
  name = var.app_image != "" ? var.app_image : "${var.project}:local"

  dynamic "build" {
    for_each = var.app_image == "" ? [1] : []
    content {
      context = local.repo_root
    }
  }
  keep_locally = true
}

resource "docker_container" "app" {
  name    = "${var.project}-app"
  image   = docker_image.app.image_id
  restart = "unless-stopped"

  env = compact([
    "DATA_MODE=${var.data_mode}",
    "LLM_MODE=${var.llm_mode}",
    "GRAFANA_URL=http://localhost:${var.grafana_port}",
    "PROMETHEUS_URL=http://localhost:${var.prometheus_port}",
    var.anthropic_api_key != "" ? "ANTHROPIC_API_KEY=${var.anthropic_api_key}" : "",
  ])

  ports {
    internal = 8000
    external = var.app_port
  }
  volumes {
    volume_name    = docker_volume.app_data.name
    container_path = "/app/data"
  }
  networks_advanced {
    name    = docker_network.cc.name
    aliases = ["app"]
  }
}

# --------------------------------------------------------------------------- Prometheus
resource "docker_image" "prometheus" {
  name         = "prom/prometheus:v3.5.0"
  keep_locally = true
}

resource "docker_container" "prometheus" {
  name    = "${var.project}-prometheus"
  image   = docker_image.prometheus.image_id
  restart = "unless-stopped"
  command = ["--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.retention.time=15d"]

  ports {
    internal = 9090
    external = var.prometheus_port
  }
  volumes {
    host_path      = "${local.monitoring}/prometheus.yml"
    container_path = "/etc/prometheus/prometheus.yml"
    read_only      = true
  }
  volumes {
    host_path      = "${local.monitoring}/alerts.yml"
    container_path = "/etc/prometheus/alerts.yml"
    read_only      = true
  }
  volumes {
    volume_name    = docker_volume.prom_data.name
    container_path = "/prometheus"
  }
  networks_advanced {
    name    = docker_network.cc.name
    aliases = ["prometheus"]
  }
  depends_on = [docker_container.app]
}

# --------------------------------------------------------------------------- Grafana
resource "docker_image" "grafana" {
  name         = "grafana/grafana:12.1.0"
  keep_locally = true
}

resource "docker_container" "grafana" {
  name    = "${var.project}-grafana"
  image   = docker_image.grafana.image_id
  restart = "unless-stopped"

  env = [
    "GF_SECURITY_ADMIN_USER=admin",
    "GF_SECURITY_ADMIN_PASSWORD=${var.grafana_admin_password}",
    "GF_AUTH_ANONYMOUS_ENABLED=true",
    "GF_AUTH_ANONYMOUS_ORG_ROLE=Viewer",
    "GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH=/var/lib/grafana/dashboards/centro-control.json",
  ]
  ports {
    internal = 3000
    external = var.grafana_port
  }
  volumes {
    host_path      = "${local.monitoring}/grafana/provisioning"
    container_path = "/etc/grafana/provisioning"
    read_only      = true
  }
  volumes {
    host_path      = "${local.monitoring}/grafana/dashboards"
    container_path = "/var/lib/grafana/dashboards"
    read_only      = true
  }
  volumes {
    volume_name    = docker_volume.grafana_data.name
    container_path = "/var/lib/grafana"
  }
  networks_advanced {
    name = docker_network.cc.name
  }
  depends_on = [docker_container.prometheus]
}
