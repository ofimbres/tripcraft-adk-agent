output "service_url" {
  description = "HTTPS endpoint URL of the deployed Cloud Run service."
  value       = google_cloud_run_v2_service.tripcraft.uri
}

output "runtime_service_account_email" {
  description = "Least-privilege service account email assigned to Cloud Run."
  value       = google_service_account.runtime.email
}

output "artifact_registry_repository" {
  description = "Artifact Registry Docker repository URI prefix."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.agent.repository_id}"
}

output "secret_id" {
  description = "Secret Manager secret ID holding the Gemini API key."
  value       = google_secret_manager_secret.gemini_api_key.secret_id
}
