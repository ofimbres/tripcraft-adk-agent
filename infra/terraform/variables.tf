variable "project_id" {
  description = "Google Cloud project ID (placeholder only — never commit real IDs)."
  type        = string
  validation {
    condition     = length(var.project_id) > 0
    error_message = "project_id must be a non-empty string."
  }
}

variable "region" {
  description = "Google Cloud region for Artifact Registry and Cloud Run."
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Name of the Cloud Run service and associated resources."
  type        = string
  default     = "tripcraft-adk-agent"
}

variable "repository_id" {
  description = "Artifact Registry Docker repository ID."
  type        = string
  default     = "tripcraft-images"
}

variable "container_image" {
  description = "Fully qualified container image URI to deploy to Cloud Run."
  type        = string
}

variable "model_name" {
  description = "Fast-tier Gemini model identifier for intake, parallel research, validation, and formatting."
  type        = string
  default     = "gemini-2.5-flash"
}

variable "reasoning_model_name" {
  description = "Reasoning-tier Gemini model identifier for multi-constraint itinerary synthesis and refinement."
  type        = string
  default     = "gemini-2.5-pro"
}

variable "session_backend" {
  description = "Session backend mode (in_memory or database)."
  type        = string
  default     = "in_memory"
  validation {
    condition     = contains(["in_memory", "database"], var.session_backend)
    error_message = "session_backend must be either 'in_memory' or 'database'."
  }
}

variable "memory_backend" {
  description = "Long-term memory backend mode (in_memory or vertex)."
  type        = string
  default     = "in_memory"
  validation {
    condition     = contains(["in_memory", "vertex"], var.memory_backend)
    error_message = "memory_backend must be either 'in_memory' or 'vertex'."
  }
}

variable "otel_exporter" {
  description = "OpenTelemetry exporter mode (jsonl, console, otlp, or none)."
  type        = string
  default     = "none"
  validation {
    condition     = contains(["jsonl", "console", "otlp", "none"], var.otel_exporter)
    error_message = "otel_exporter must be one of: jsonl, console, otlp, none."
  }
}

variable "min_instances" {
  description = "Minimum Cloud Run container instances."
  type        = number
  default     = 0
  validation {
    condition     = var.min_instances >= 0 && var.min_instances <= 10
    error_message = "min_instances must be between 0 and 10."
  }
}

variable "max_instances" {
  description = "Maximum Cloud Run container instances."
  type        = number
  default     = 3
  validation {
    condition     = var.max_instances >= 1 && var.max_instances <= 20
    error_message = "max_instances must be between 1 and 20."
  }
}

variable "allow_unauthenticated" {
  description = "Allow unauthenticated HTTP invocation on Cloud Run (false by default for safety)."
  type        = bool
  default     = false
}

variable "gemini_api_key_secret_id" {
  description = "Secret Manager secret ID storing the Gemini API key."
  type        = string
  default     = "tripcraft-gemini-api-key"
}

variable "labels" {
  description = "Common labels applied to supported Google Cloud resources."
  type        = map(string)
  default = {
    app         = "tripcraft"
    environment = "sandbox"
    managed_by  = "terraform"
  }
}
