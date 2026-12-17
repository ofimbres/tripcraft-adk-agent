# TripCraft Terraform Infrastructure

Parameterized Google Cloud Infrastructure as Code (`IaC`) for deploying TripCraft to Cloud Run with least-privilege IAM, Artifact Registry, Secret Manager, and observability APIs enabled.

> **Security note:** Never commit `terraform.tfvars`, `.terraform/`, or `*.tfstate*` files. All defaults in this folder are strictly synthetic placeholders.

## Resources Provisioned
- Required APIs: Cloud Run, Artifact Registry, Secret Manager, Cloud Trace, Cloud Logging, Vertex AI.
- Artifact Registry Docker repository.
- Dedicated least-privilege runtime service account (`cloudtrace.agent`, `logging.logWriter`, `aiplatform.user`, and scoped `secretmanager.secretAccessor`).
- Secret Manager secret container (`tripcraft-gemini-api-key`) — populate the secret version out-of-band.
- Cloud Run v2 service on port `8080` with `/healthz` startup and liveness probes, resource limits, and OpenTelemetry configuration.

## Quick Commands

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your personal sandbox project ID

# Validate without remote state or cloud credentials (same check run in CI)
terraform fmt -check -recursive
terraform init -backend=false
terraform validate

# Deploy (requires authenticated gcloud + populated Secret Manager version)
terraform init
terraform plan -var-file=terraform.tfvars
terraform apply -var-file=terraform.tfvars
```

Tear down all sandbox resources when finished:

```bash
terraform destroy -var-file=terraform.tfvars
```
