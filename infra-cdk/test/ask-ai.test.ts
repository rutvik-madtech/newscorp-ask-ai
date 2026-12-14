// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: Apache-2.0

import * as cdk from "aws-cdk-lib"
import { Annotations, Match, Template } from "aws-cdk-lib/assertions"
import { FastMainStack } from "../lib/fast-main-stack"
import { AppConfig, ConfigManager } from "../lib/utils/config-manager"

// The Ask AI knowledge-base agent: memory strategies, runtime settings, IAM and the sessions API.
function build(edit: (config: AppConfig) => void = () => {}) {
  const config = new ConfigManager("config.yaml").getProps()
  config.knowledge_base.id = "KB12345678"
  edit(config)
  const app = new cdk.App({ context: { "aws:cdk:bundling-stacks": [] } })
  const stack = new FastMainStack(app, "ask-ai-test", {
    config,
    env: { account: "111111111111", region: "us-east-1" },
  })
  return { stack, template: Template.fromStack(stack) }
}

const statementsOf = (template: Template) =>
  Object.values(template.findResources("AWS::IAM::Policy")).flatMap(
    (policy: any) => policy.Properties.PolicyDocument.Statement
  )

const asArray = (value: unknown) => (Array.isArray(value) ? value : [value])

describe("Ask AI knowledge-base agent", () => {
  const { template } = build()

  test("memory keeps history and extracts facts, preferences and chat summaries", () => {
    template.hasResourceProperties("AWS::BedrockAgentCore::Memory", {
      EventExpiryDuration: 30,
      MemoryStrategies: Match.arrayWith([
        Match.objectLike({
          SemanticMemoryStrategy: Match.objectLike({ Namespaces: ["/facts/{actorId}"] }),
        }),
        Match.objectLike({
          UserPreferenceMemoryStrategy: Match.objectLike({
            Namespaces: ["/preferences/{actorId}"],
          }),
        }),
        Match.objectLike({
          SummaryMemoryStrategy: Match.objectLike({
            Namespaces: ["/summaries/{actorId}/{sessionId}"],
          }),
        }),
      ]),
    })
  })

  test("runtime gets the knowledge base, model and chat settings", () => {
    template.hasResourceProperties("AWS::BedrockAgentCore::Runtime", {
      EnvironmentVariables: Match.objectLike({
        KB_ID: "KB12345678",
        KB_REGION: "us-east-1",
        KB_NUMBER_OF_RESULTS: "6",
        MODEL_ID: "anthropic.claude-sonnet-5-5",
        FALLBACK_MODEL_ID: "anthropic.claude-sonnet-5",
        MODEL_EFFORT: "medium",
        MODEL_MAX_TOKENS: "16000",
        SHOW_THINKING: "true",
        HISTORY_TURNS: "20",
        MAX_TOOL_ROUNDS: "6",
        USE_LONG_TERM_MEMORY: "true",
        SESSIONS_TABLE_NAME: Match.anyValue(),
        SESSION_TTL_DAYS: "30",
      }),
    })
  })

  test("runtime role can call Claude in Amazon Bedrock and search only this knowledge base", () => {
    const statements = statementsOf(template)
    const retrieve = statements.find(s => s.Sid === "KnowledgeBaseRetrieve")
    expect(retrieve.Action).toBe("bedrock:Retrieve")
    expect(JSON.stringify(retrieve.Resource)).toContain(
      ":bedrock:us-east-1:111111111111:knowledge-base/KB12345678"
    )
    const inference = statements.find(s => s.Sid === "ClaudeInAmazonBedrock")
    expect(inference.Action).toBe("bedrock-mantle:CreateInference")
  })

  test("sessions table has a TTL and a most-recent-first index", () => {
    template.hasResourceProperties("AWS::DynamoDB::Table", {
      TableName: "ask-ai-sessions",
      KeySchema: [
        { AttributeName: "userId", KeyType: "HASH" },
        { AttributeName: "sessionId", KeyType: "RANGE" },
      ],
      TimeToLiveSpecification: { AttributeName: "expiresAt", Enabled: true },
      LocalSecondaryIndexes: [
        Match.objectLike({
          IndexName: "byUpdatedAt",
          KeySchema: [
            { AttributeName: "userId", KeyType: "HASH" },
            { AttributeName: "updatedAt", KeyType: "RANGE" },
          ],
        }),
      ],
    })
  })

  test("sessions routes require Cognito and are never cached", () => {
    const methods = Object.values(template.findResources("AWS::ApiGateway::Method")).map(
      (m: any) => m.Properties
    )
    const authorized = methods.filter(m => m.HttpMethod !== "OPTIONS")
    // POST /feedback plus GET /sessions and GET, PATCH, DELETE /sessions/{sessionId}
    expect(authorized).toHaveLength(5)
    for (const method of authorized) {
      expect(method.AuthorizationType).toBe("COGNITO_USER_POOLS")
    }

    const stage = Object.values(template.findResources("AWS::ApiGateway::Stage"))[0] as any
    const settings = stage.Properties.MethodSettings
    for (const resourcePath of ["/~1sessions", "/~1sessions~1{sessionId}"]) {
      expect(settings).toContainEqual(
        expect.objectContaining({
          ResourcePath: resourcePath,
          HttpMethod: "GET",
          CachingEnabled: false,
        })
      )
    }
  })

  test("CORS preflight allows the sessions methods", () => {
    const options = Object.values(template.findResources("AWS::ApiGateway::Method"))
      .map((m: any) => m.Properties)
      .filter(m => m.HttpMethod === "OPTIONS")
    const allowed = JSON.stringify(options.map(o => o.Integration.IntegrationResponses))
    for (const verb of ["GET", "PATCH", "DELETE"]) {
      expect(allowed).toContain(verb)
    }
  })

  test("sessions Lambda can read and delete chat history but not create it", () => {
    const history = statementsOf(template).find(s => s.Sid === "ChatHistoryAccess")
    expect(asArray(history.Action).sort()).toEqual([
      "bedrock-agentcore:BatchDeleteMemoryRecords",
      "bedrock-agentcore:DeleteEvent",
      "bedrock-agentcore:ListEvents",
      "bedrock-agentcore:ListMemoryRecords",
    ])
    template.hasResourceProperties("AWS::Lambda::Function", {
      FunctionName: "ask-ai-sessions",
      Environment: {
        Variables: Match.objectLike({ SESSIONS_INDEX_NAME: "byUpdatedAt" }),
      },
    })
  })

  test("a turned-off fallback reaches the agent as 'none'", () => {
    const { template: noFallback } = build(config => {
      config.model.refusal_fallback_id = ""
    })
    noFallback.hasResourceProperties("AWS::BedrockAgentCore::Runtime", {
      EnvironmentVariables: Match.objectLike({ FALLBACK_MODEL_ID: "none" }),
    })
  })

  test("deployment stops with a clear error until the knowledge base id is set", () => {
    const { stack } = build(config => {
      config.knowledge_base.id = ""
    })
    Annotations.fromStack(stack).hasError(
      "*",
      Match.stringLikeRegexp("knowledge_base.id is required")
    )
  })

  test("without long-term memory only the fact strategy remains", () => {
    const { template: shortTerm } = build(config => {
      config.backend.use_long_term_memory = false
    })
    const memory = Object.values(shortTerm.findResources("AWS::BedrockAgentCore::Memory"))[0] as any
    expect(memory.Properties.MemoryStrategies).toHaveLength(1)
  })
})
