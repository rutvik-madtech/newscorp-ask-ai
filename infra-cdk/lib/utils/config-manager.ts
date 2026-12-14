import * as fs from "fs"
import * as path from "path"
import * as yaml from "yaml"

const MAX_STACK_NAME_BASE_LENGTH = 35

export type DeploymentType = "docker" | "zip"

/**
 * Network mode for the AgentCore Runtime.
 * - PUBLIC: Runtime is accessible over the public internet (default).
 * - VPC: Runtime is deployed into a user-provided VPC for private network isolation.
 */
export type NetworkMode = "PUBLIC" | "VPC"

/**
 * VPC configuration for deploying the AgentCore Runtime into an existing VPC.
 * Required when network_mode is "VPC".
 */
export interface VpcConfig {
  /** The ID of the existing VPC to deploy into (e.g. "vpc-0abc1234def56789a"). */
  vpc_id: string
  /** List of subnet IDs within the VPC where the runtime will be placed. */
  subnet_ids: string[]
  /** Optional list of security group IDs. If omitted, a default security group is created. */
  security_group_ids?: string[]
}

/** Bedrock Knowledge Base search type. Empty uses the knowledge base's default. */
export type KbSearchType = "" | "HYBRID" | "SEMANTIC"

/** Effort levels accepted by Claude (output_config.effort). */
export type EffortLevel = "low" | "medium" | "high" | "xhigh" | "max"
const EFFORT_LEVELS: EffortLevel[] = ["low", "medium", "high", "xhigh", "max"]

/**
 * The existing Amazon Bedrock Knowledge Base the anthropic-kb-agent pattern answers from.
 */
export interface KnowledgeBaseConfig {
  /** Knowledge base ID (10 letters and digits). Required by the anthropic-kb-agent pattern. */
  id: string
  /** Region of the knowledge base. Empty means the stack's region. */
  region: string
  /** One line on what the knowledge base holds; added to the system prompt. */
  description: string
  /** Passages returned per search (1-25). Defaults to 6. */
  number_of_results: number
  /** HYBRID, SEMANTIC, or empty for the knowledge base default. */
  search_type: KbSearchType
}

/** Claude model settings for the anthropic-kb-agent pattern (Claude in Amazon Bedrock). */
export interface ModelConfig {
  /** Model ID on the bedrock-mantle endpoint. Defaults to anthropic.claude-sonnet-5-5. */
  id: string
  /**
   * Model that retries a request the main model declines (client-side refusal fallback).
   * Defaults to anthropic.claude-sonnet-5. An empty string turns the fallback off.
   */
  refusal_fallback_id: string
  /** Effort level. Defaults to medium. */
  effort: EffortLevel
  /** Output token limit per model call (1024-128000). Defaults to 16000. */
  max_tokens: number
  /** Stream reasoning summaries to the UI. Defaults to true. */
  show_thinking: boolean
}

export interface AppConfig {
  stack_name_base: string
  admin_user_email?: string | null
  knowledge_base: KnowledgeBaseConfig
  model: ModelConfig
  backend: {
    pattern: string
    deployment_type: DeploymentType
    /** Name for the agent runtime. Valid characters: a-z, A-Z, 0-9, _. Defaults to "FASTAgent". */
    agent_name: string
    /** Network mode for the AgentCore Runtime. Defaults to "PUBLIC". */
    network_mode: NetworkMode
    /** VPC configuration. Required when network_mode is "VPC". */
    vpc?: VpcConfig
    /**
     * Enable long-term memory (SemanticMemoryStrategy) for the agent.
     * When true, the agent extracts and retrieves facts across sessions.
     * This incurs additional costs: $0.75/1,000 records stored + $0.50/1,000 retrievals.
     * Defaults to false.
     */
    use_long_term_memory: boolean
    /**
     * Number of facts to retrieve per turn when long-term memory is enabled.
     * Maps to the top_k parameter of RetrievalConfig. Defaults to 10.
     */
    ltm_top_k: number
    /**
     * Minimum similarity threshold for long-term memory retrieval.
     * Maps to the relevance_score parameter of RetrievalConfig. Defaults to 0.3.
     */
    ltm_relevance_score: number
    /**
     * Discover and auto-connect MCP servers from an AWS Agent Registry.
     * Lightweight: no DynamoDB, no UI, no per-user preferences. Defaults to disabled.
     */
    mcp_registry: McpRegistryConfig
    /** Example MCP server (gateway/tools/qr_code) as a Gateway MCP server target. Default off. */
    qr_code_target: { enabled: boolean }
    /** Earlier chat turns replayed to the model (0-100). Defaults to 20. */
    history_turns: number
    /** Model calls per question; the last one cannot search (1-20). Defaults to 6. */
    max_tool_rounds: number
    /** Days that chat history (memory events) and chat list entries are kept (7-365). Defaults to 30. */
    memory_expiry_days: number
  }
}

/**
 * Runtime MCP-server discovery from an AWS Agent Registry.
 *
 * When enabled, the agent lists the registry's Approved `recordType=MCP`
 * records and auto-connects to each public streamable-HTTP server as a live
 * MCP client. Discovery happens at agent runtime, so no servers are declared
 * at deploy time and no gateway targets are created.
 */
export interface McpRegistryConfig {
  /** Master switch. When false (default) the feature is completely inert. */
  enabled: boolean
  /** ARN or id of the AWS Agent Registry to discover records from. Required when enabled. */
  registry_id: string
}

function integerSetting(
  value: unknown,
  name: string,
  defaultValue: number,
  min: number,
  max: number
): number {
  if (value === undefined || value === null || value === "") {
    return defaultValue
  }
  const parsed = Number(value)
  if (!Number.isInteger(parsed) || parsed < min || parsed > max) {
    throw new Error(`${name} must be a whole number from ${min} to ${max}, got '${value}'.`)
  }
  return parsed
}

function stringSetting(value: unknown, defaultValue: string): string {
  if (value === undefined || value === null) {
    return defaultValue
  }
  return String(value).trim()
}

function parseKnowledgeBase(raw: any): KnowledgeBaseConfig {
  const id = stringSetting(raw?.id, "")
  if (id && !/^[0-9a-zA-Z]{10}$/.test(id)) {
    throw new Error(`knowledge_base.id must be 10 letters and digits, got '${id}'.`)
  }
  const region = stringSetting(raw?.region, "")
  if (region && !/^[a-z]{2}(-[a-z]+)+-\d$/.test(region)) {
    throw new Error(`knowledge_base.region is not an AWS region name: '${region}'.`)
  }
  const searchType = stringSetting(raw?.search_type, "").toUpperCase()
  if (searchType !== "" && searchType !== "HYBRID" && searchType !== "SEMANTIC") {
    throw new Error(
      `knowledge_base.search_type must be HYBRID, SEMANTIC or empty, got '${raw?.search_type}'.`
    )
  }
  const description = stringSetting(raw?.description, "").replace(/\s+/g, " ")
  if (description.length > 1000) {
    throw new Error(`knowledge_base.description is too long (limit 1000 characters).`)
  }
  return {
    id,
    region,
    description,
    number_of_results: integerSetting(
      raw?.number_of_results,
      "knowledge_base.number_of_results",
      6,
      1,
      25
    ),
    search_type: searchType as KbSearchType,
  }
}

function parseModel(raw: any): ModelConfig {
  const effort = stringSetting(raw?.effort, "medium").toLowerCase() as EffortLevel
  if (!EFFORT_LEVELS.includes(effort)) {
    throw new Error(
      `model.effort must be one of ${EFFORT_LEVELS.join(", ")}, got '${raw?.effort}'.`
    )
  }
  return {
    id: stringSetting(raw?.id, "") || "anthropic.claude-sonnet-5-5",
    refusal_fallback_id: stringSetting(raw?.refusal_fallback_id, "anthropic.claude-sonnet-5"),
    effort,
    max_tokens: integerSetting(raw?.max_tokens, "model.max_tokens", 16000, 1024, 128000),
    show_thinking: raw?.show_thinking !== false,
  }
}

export class ConfigManager {
  private config: AppConfig

  constructor(configFile: string) {
    this.config = this._loadConfig(configFile)
  }

  private _loadConfig(configFile: string): AppConfig {
    let configPath: string

    // Uses the specified configFile if the file exists
    // otherwise fallsback to existing behavior where the configFile should be
    // named config.yaml and be in the infra-cdk directory. Throws an error if the
    // configFile does not exist and is not the default "config.yaml"
    if (fs.existsSync(configFile)) {
      configPath = configFile
    } else {
      if (path.basename(configFile) !== "config.yaml") {
        throw new Error(`Configuration file '${configFile}' not found.`)
      }
      const defaultConfigPath = path.join(__dirname, "..", "..", configFile) // nosemgrep: javascript.lang.security.audit.path-traversal.path-join-resolve-traversal.path-join-resolve-traversal
      configPath = defaultConfigPath
    }
    if (!fs.existsSync(configPath)) {
      throw new Error(
        `Configuration file ${configPath} does not exist. Please create config.yaml file.`
      )
    }

    try {
      const fileContent = fs.readFileSync(configPath, "utf8")
      const parsedConfig = yaml.parse(fileContent) as AppConfig

      const deploymentType = parsedConfig.backend?.deployment_type || "docker"
      if (deploymentType !== "docker" && deploymentType !== "zip") {
        throw new Error(
          `Invalid deployment_type '${deploymentType}' in ${configPath}. Must be 'docker' or 'zip'.`
        )
      }

      const stackNameBase = parsedConfig.stack_name_base
      if (!stackNameBase) {
        throw new Error(`stack_name_base is required in ${configPath}`)
      }
      if (stackNameBase.length > MAX_STACK_NAME_BASE_LENGTH) {
        throw new Error(
          `stack_name_base '${stackNameBase}' is too long (${stackNameBase.length} chars). ` +
            `Maximum length is ${MAX_STACK_NAME_BASE_LENGTH} characters due to AWS AgentCore runtime naming constraints.`
        )
      }

      // Validate network_mode if provided
      const networkMode = parsedConfig.backend?.network_mode || "PUBLIC"
      if (networkMode !== "PUBLIC" && networkMode !== "VPC") {
        throw new Error(
          `Invalid network_mode '${networkMode}' in ${configPath}. Must be 'PUBLIC' or 'VPC'.`
        )
      }

      // Validate VPC configuration when network_mode is VPC
      const vpcConfig = parsedConfig.backend?.vpc
      if (networkMode === "VPC") {
        if (!vpcConfig) {
          throw new Error(
            `backend.vpc configuration is required in ${configPath} when network_mode is 'VPC'.`
          )
        }
        if (!vpcConfig.vpc_id) {
          throw new Error(
            `backend.vpc.vpc_id is required in ${configPath} when network_mode is 'VPC'.`
          )
        }
        if (!vpcConfig.subnet_ids || vpcConfig.subnet_ids.length === 0) {
          throw new Error(
            `backend.vpc.subnet_ids must contain at least one subnet ID in ${configPath} when network_mode is 'VPC'.`
          )
        }
      }

      // Validate MCP registry discovery configuration.
      // Fail loud: enabling discovery without a registry id is a deploy-time mistake.
      const mcpRegistryEnabled = parsedConfig.backend?.mcp_registry?.enabled === true
      const mcpRegistryId = (parsedConfig.backend?.mcp_registry?.registry_id ?? "").trim()
      if (mcpRegistryEnabled && !mcpRegistryId) {
        throw new Error(
          `backend.mcp_registry.registry_id is required in ${configPath} when backend.mcp_registry.enabled is true.`
        )
      }

      const rawBackend: any = parsedConfig.backend ?? {}

      return {
        stack_name_base: stackNameBase,
        admin_user_email: parsedConfig.admin_user_email || null,
        knowledge_base: parseKnowledgeBase((parsedConfig as any).knowledge_base),
        model: parseModel((parsedConfig as any).model),
        backend: {
          pattern: parsedConfig.backend?.pattern || "strands-single-agent",
          deployment_type: deploymentType,
          agent_name: parsedConfig.backend?.agent_name || "FASTAgent",
          network_mode: networkMode,
          vpc: vpcConfig,
          use_long_term_memory: parsedConfig.backend?.use_long_term_memory === true,
          ltm_top_k: parsedConfig.backend?.ltm_top_k ?? 10,
          ltm_relevance_score: parsedConfig.backend?.ltm_relevance_score ?? 0.3,
          mcp_registry: {
            enabled: mcpRegistryEnabled,
            registry_id: mcpRegistryId,
          },
          qr_code_target: {
            enabled: parsedConfig.backend?.qr_code_target?.enabled === true,
          },
          history_turns: integerSetting(
            rawBackend.history_turns,
            "backend.history_turns",
            20,
            0,
            100
          ),
          max_tool_rounds: integerSetting(
            rawBackend.max_tool_rounds,
            "backend.max_tool_rounds",
            6,
            1,
            20
          ),
          memory_expiry_days: integerSetting(
            rawBackend.memory_expiry_days,
            "backend.memory_expiry_days",
            30,
            7,
            365
          ),
        },
      }
    } catch (error) {
      throw new Error(`Failed to parse configuration file ${configPath}: ${error}`)
    }
  }

  public getProps(): AppConfig {
    return this.config
  }

  public get(key: string, defaultValue?: any): any {
    const keys = key.split(".")
    let value: any = this.config

    for (const k of keys) {
      if (typeof value === "object" && value !== null && k in value) {
        // nosemgrep: javascript.lang.security.audit.prototype-pollution.prototype-pollution-loop.prototype-pollution-loop — iterates over a trusted local YAML config object, not user-controlled input
        value = value[k]
      } else {
        return defaultValue
      }
    }

    return value
  }
}
