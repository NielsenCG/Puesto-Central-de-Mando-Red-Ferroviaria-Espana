# Despliegue con Terraform

Despliega lo mismo que `docker-compose.yml` (la aplicación, Prometheus y Grafana) en Docker, ya sea en nuestro equipo o en un servidor. Usamos el proveedor [`kreuzwerker/docker`](https://registry.terraform.io/providers/kreuzwerker/docker).

```bash
cd infra/terraform
export TF_VAR_grafana_admin_password='una-clave-segura'
export TF_VAR_anthropic_api_key='sk-ant-...'      # opcional, sin ella las consultas se contestan con reglas
terraform init
terraform plan
terraform apply
terraform output
```

| Variable | Para qué sirve | Por defecto |
|---|---|---|
| `docker_host` | Dónde está Docker (`unix:///var/run/docker.sock`, `npipe:////./pipe/docker_engine`, `ssh://user@host`) | socket local |
| `app_image` | Imagen ya publicada, por ejemplo la que sube el workflow de CD a GHCR. Si está vacía se crea con el `Dockerfile` | `""` |
| `data_mode` | `live` (APIs públicas) o `demo` (simulador) | `live` |
| `llm_mode` | `auto`, `claude` u `offline` | `auto` |
| `anthropic_api_key` | Clave de Anthropic | `""` |
| `grafana_admin_password` | Contraseña de Grafana, es obligatoria | no tiene |

Las claves se pasan con variables `TF_VAR_*` y están marcadas como `sensitive`, así no se escriben en ningún archivo que se suba a GitHub. Hay que tener en cuenta que el estado (`*.tfstate`) sí las guarda sin cifrar. Está en `.gitignore`, pero en un entorno real habría que guardarlo en un backend remoto cifrado.

Para llevarlo a la nube bastaría con crear una máquina virtual con el proveedor que queramos y poner su dirección SSH en `docker_host`. Lo he dejado solo con Docker para que se pueda probar sin tener una cuenta de pago.

Para borrarlo todo se usa `terraform destroy`.
