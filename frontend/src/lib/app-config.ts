/** The app settings in aws-exports.json that the chat uses (written by deploy-frontend.py). */
export interface AppConfig {
  agentRuntimeArn?: string
  awsRegion?: string
  agentPattern?: string
  /** Base URL of the REST API, ending in "/"; it serves /feedback and /sessions */
  feedbackApiUrl?: string
}

let configPromise: Promise<AppConfig> | null = null

/** Load aws-exports.json once; a failed load is retried on the next call. */
export function loadAppConfig(): Promise<AppConfig> {
  if (!configPromise) {
    configPromise = fetch("/aws-exports.json")
      .then(response => {
        if (!response.ok) throw new Error(`Failed to load configuration (${response.status})`)
        return response.json() as Promise<AppConfig>
      })
      .catch(error => {
        configPromise = null
        throw error
      })
  }
  return configPromise
}

/** For tests */
export function resetAppConfig(): void {
  configPromise = null
}
