# Infraestructura como código (Terraform)

Despliega la misma pila que `docker-compose.yml` (aplicación, Prometheus y Grafana) sobre cualquier
host Docker, local o remoto, con el proveedor [`kreuzwerker/docker`](https://registry.terraform.io/providers/kreuzwerker/docker).

```bash
cd infra/terraform
export TF_VAR_grafana_admin_password='una-clave-segura'
export TF_VAR_anthropic_api_key='sk-ant-...'      # opcional: sin ella se usa el agente determinista
terraform init
terraform plan
terraform apply
terraform output
```

| Variable | Descripción | Por defecto |
|---|---|---|
| `docker_host` | Host Docker (`unix:///var/run/docker.sock`, `npipe:////./pipe/docker_engine`, `ssh://user@host`) | socket local |
| `app_image` | Imagen publicada (p. ej. la de GHCR generada por el workflow CD). Vacío: se construye desde el `Dockerfile` | `""` |
| `data_mode` | `live` (APIs públicas) o `demo` (simulador) | `live` |
| `llm_mode` | `auto`, `claude` u `offline` | `auto` |
| `anthropic_api_key` | Clave de Anthropic (sensible) | `""` |
| `grafana_admin_password` | Contraseña de Grafana (sensible, obligatoria) | — |

Los secretos se pasan con `TF_VAR_*` y se marcan `sensitive`; no se escriben en ficheros versionados.
El estado (`*.tfstate`) contiene los valores sensibles en claro: está en `.gitignore` y en un entorno real
debería guardarse en un backend remoto cifrado.

Para llevarlo a la nube bastaría con apuntar `docker_host` a una VM (por SSH) creada con el proveedor
del cloud correspondiente; se ha mantenido el alcance en Docker para que sea reproducible sin cuenta de pago.

Para eliminarlo todo: `terraform destroy`.
