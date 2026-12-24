import * as path from 'node:path';
import { fileURLToPath } from 'node:url';
import * as cdk from 'aws-cdk-lib';
import * as agentcore from 'aws-cdk-lib/aws-bedrockagentcore';
import * as ecrAssets from 'aws-cdk-lib/aws-ecr-assets';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as cr from 'aws-cdk-lib/custom-resources';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as s3 from 'aws-cdk-lib/aws-s3';
import type { Construct } from 'constructs';
import { CLAUDE_CREDITS_ENV } from './claude-credits.js';
import { BedrockProfiles, modelArns } from './bedrock-profiles.js';

const currentDir = path.dirname(fileURLToPath(import.meta.url));

export interface AgentStackProps extends cdk.StackProps {
  // ツールの Gateway（MinorunKnowledge が持つ）
  readonly toolsGateway: { gatewayArn: string; mcpUrl: string };
  readonly knowledgeBucketName: string;
  // URL からスライドを作るツール make_slides が使う（MinorunSlides が持つ）
  readonly slides: { runtimeArn: string; tableArn: string; tableName: string; bucketName: string };
}

export class AgentStack extends cdk.Stack {
  readonly runtime: agentcore.CfnRuntime;
  readonly legacyRuntime: agentcore.CfnRuntime;
  readonly runtimeV2: agentcore.CfnRuntime;
  readonly conversationLog: dynamodb.Table;
  // 質問に添える画像の一時置き場（画面が直接送り、エージェントが読んだら消す）
  readonly uploadBucket: s3.Bucket;

  constructor(scope: Construct, id: string, props: AgentStackProps) {
    super(scope, id, props);

    const image = new ecrAssets.DockerImageAsset(this, 'RuntimeImage', {
      directory: path.join(currentDir, '../../agent'),
      platform: ecrAssets.Platform.LINUX_ARM64,
      exclude: ['.venv', '**/__pycache__', '**/*.pyc'],
      ignoreMode: cdk.IgnoreMode.GLOB,
    });

    const role = new iam.Role(this, 'RuntimeRole', {
      roleName: 'minorun-agent-runtime',
      assumedBy: new iam.ServicePrincipal('bedrock-agentcore.amazonaws.com'),
    });
    role.addToPolicy(new iam.PolicyStatement({ actions: ['ecr:GetAuthorizationToken'], resources: ['*'] }));
    image.repository.grantPull(role);
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream'],
      resources: modelArns(this, ['global.anthropic.claude-sonnet-5-5', 'global.anthropic.claude-haiku-5-5', 'us.amazon.ergo-1.0']),
    }));
    // このアプリ専用の推論プロファイル（回答・補助・Ergo）。Bedrock を呼ぶときだけ使い、費用を別に数える（bedrock-profiles.ts）
    const profiles = new BedrockProfiles(this, 'agent');
    profiles.add('AnswerProfile', 'global.anthropic.claude-sonnet-5-5', 'answer');
    profiles.add('AuxProfile', 'global.anthropic.claude-haiku-5-5', 'aux');
    profiles.add('ErgoProfile', 'us.amazon.ergo-1.0', 'ergo');
    profiles.grant(role);
    role.addToPolicy(new iam.PolicyStatement({ actions: ['logs:DescribeLogGroups'], resources: ['*'] }));
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['logs:CreateLogGroup', 'logs:CreateLogStream', 'logs:PutLogEvents'],
      resources: [
        `arn:${this.partition}:logs:${this.region}:${this.account}:log-group:/aws/bedrock-agentcore/runtimes/*`,
        `arn:${this.partition}:logs:${this.region}:${this.account}:log-group:/aws/bedrock-agentcore/runtimes/*:*`,
      ],
    }));
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['xray:PutTelemetryRecords', 'xray:PutTraceSegments', 'cloudwatch:PutMetricData'],
      resources: ['*'],
    }));

    // 会話中の文脈（やり取りとこれまでの話題の要約の控え）。7日で消える（2026-10-25 決定）
    const memory = new agentcore.CfnMemory(this, 'Memory', {
      name: 'minorun_agent_memory',
      description: 'みのるんエージェントの会話の文脈（7日）と、ログインした人の長期記憶',
      eventExpiryDuration: 7,
      // Google でログインした人の会話（conversational のイベント）だけから、好みと事実を抜き出して残す
      memoryStrategies: [
        { userPreferenceMemoryStrategy: { name: 'preferences', namespaces: ['/users/{actorId}/preferences'] } },
        { semanticMemoryStrategy: { name: 'facts', namespaces: ['/users/{actorId}/facts'] } },
      ],
    });
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['bedrock-agentcore:CreateEvent', 'bedrock-agentcore:ListEvents', 'bedrock-agentcore:GetEvent',
        'bedrock-agentcore:RetrieveMemoryRecords'],
      resources: [memory.attrMemoryArn],
    }));

    // 後から分析するための1問1行。期限なし（2026-10-25 決定）。pk = 会話ID、sk = 時刻
    const log = new dynamodb.Table(this, 'ConversationLog', {
      tableName: 'minorun-agent-conversations',
      partitionKey: { name: 'pk', type: dynamodb.AttributeType.STRING },
      sortKey: { name: 'sk', type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      removalPolicy: cdk.RemovalPolicy.RETAIN,
      // 1行ごとの「最初の文字までの時間」などを MinorunWatch がメトリクスにする
      stream: dynamodb.StreamViewType.NEW_IMAGE,
    });
    this.conversationLog = log;
    log.grantWriteData(role);

    // ツール：ツールの Gateway、セッションカタログの控え（読む・照合結果を書き戻す）
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['bedrock-agentcore:InvokeGateway'],
      resources: [props.toolsGateway.gatewayArn],
    }));
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['s3:GetObject', 's3:PutObject'],
      resources: [`arn:${this.partition}:s3:::${props.knowledgeBucketName}/sessions/*`],
    }));
    // 事前回答の新しい版（knowledge/tools/prebaked.py publish が置き、agent/prebaked.py の refresh が読む）
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['s3:GetObject'],
      resources: [`arn:${this.partition}:s3:::${props.knowledgeBucketName}/pack/*`],
    }));
    // 現地からの速報（knowledge/tools/announce.py が書き、ツール get_announcements が読む）
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['s3:GetObject'],
      resources: [`arn:${this.partition}:s3:::${props.knowledgeBucketName}/announcements/*`],
    }));
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['s3:ListBucket'],
      resources: [`arn:${this.partition}:s3:::${props.knowledgeBucketName}`],
      conditions: { StringLike: { 's3:prefix': ['sessions/*'] } },
    }));
    // 鮮度の問いは Brave を直接呼ぶ。キーは AgentCore Identity の保管庫に API キーの資格情報 brave として先に作っておく
    const vault = `arn:${this.partition}:bedrock-agentcore:${this.region}:${this.account}:token-vault/default`;
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['bedrock-agentcore:GetResourceApiKey'],
      resources: [vault, `${vault}/apikeycredentialprovider/brave`,
        `arn:${this.partition}:bedrock-agentcore:${this.region}:${this.account}:workload-identity-directory/default`,
        `arn:${this.partition}:bedrock-agentcore:${this.region}:${this.account}:workload-identity-directory/default/workload-identity/*`],
    }));
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['secretsmanager:GetSecretValue'],
      resources: [`arn:${this.partition}:secretsmanager:${this.region}:${this.account}:secret:bedrock-agentcore-identity!default/apikey/brave-*`],
    }));
    // 入口の Gateway 経由の呼び出しには workload token が付かないので、Brave のキーを読むための名前付きワークロード ID を持つ
    const braveWorkload = new agentcore.CfnWorkloadIdentity(this, 'BraveWorkload', { name: 'minorun-agent-brave' });
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['bedrock-agentcore:GetWorkloadAccessToken'],
      resources: [`arn:${this.partition}:bedrock-agentcore:${this.region}:${this.account}:workload-identity-directory/default`,
        `arn:${this.partition}:bedrock-agentcore:${this.region}:${this.account}:workload-identity-directory/default/workload-identity/${braveWorkload.name}`],
    }));

    // 回答は Claude API を先に使う（agent/fallback.py。使えなければ Bedrock）。Claude API へは ID 連携で入り、
    // 実行ロールの身元を示す証明書を STS からもらう。アカウントの Outbound web identity federation を有効にしてある
    role.addToPolicy(new iam.PolicyStatement({ actions: ['sts:GetWebIdentityToken'], resources: ['*'] }));

    // 添付画像の一時置き場。画面は確認役が出した期限つきの宛先へ直接送る（WAF と入口は本文8KBまでしか通さない）。
    // エージェントは読んだ直後に消し、読まれなかった分も1日で消える
    this.uploadBucket = new s3.Bucket(this, 'Uploads', {
      bucketName: `minorun-agent-uploads-${this.account}`,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      enforceSSL: true,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
      lifecycleRules: [{ expiration: cdk.Duration.days(1), abortIncompleteMultipartUploadAfter: cdk.Duration.days(1) }],
      cors: [{
        allowedMethods: [s3.HttpMethods.POST],
        // 画面を配るドメインをカンマ区切りで渡す（例：WEB_ORIGINS=https://agent.example.com）
        allowedOrigins: [...(process.env.WEB_ORIGINS ?? 'https://agent.example.com').split(','), 'http://localhost:5173'],
        allowedHeaders: ['*'],
        maxAge: 3600,
      }],
    });
    role.addToPolicy(new iam.PolicyStatement({
      actions: ['s3:GetObject', 's3:DeleteObject'],
      resources: [this.uploadBucket.arnForObjects('up/*')],
    }));

    // スライドの依頼：回数の表で数え、進み具合の最初の1行を書き、スライド作成機能を非同期で起動する
    // クレジットの台帳（credit#…）も同じ表。回答の額の控えと、クレジット切れの印を書く（PutItem）
    role.addToPolicy(new iam.PolicyStatement({ actions: ['dynamodb:UpdateItem', 'dynamodb:TransactWriteItems', 'dynamodb:GetItem', 'dynamodb:PutItem'], resources: [props.slides.tableArn] }));
    // 今の期に回答が Claude API で払った額を足し上げる（5分の控えが切れたときだけ）
    role.addToPolicy(new iam.PolicyStatement({ actions: ['dynamodb:Scan'], resources: [log.tableArn] }));
    role.addToPolicy(new iam.PolicyStatement({ actions: ['bedrock-agentcore:InvokeAgentRuntime'], resources: [props.slides.runtimeArn, `${props.slides.runtimeArn}/*`] }));
    role.addToPolicy(new iam.PolicyStatement({ actions: ['s3:PutObject'], resources: [`arn:${this.partition}:s3:::${props.slides.bucketName}/s/*`] }));

    // 受け口は IAM（authorizerConfiguration なし）。呼べるのは入口の Gateway のロールだけにする。
    const runtimeProps: agentcore.CfnRuntimeProps = {
      agentRuntimeName: 'minorun_agent',
      description: 'みのるんエージェント（re:Invent 2026 の Q&A）',
      agentRuntimeArtifact: { containerConfiguration: { containerUri: image.imageUri } },
      networkConfiguration: { networkMode: 'PUBLIC' },
      protocolConfiguration: 'HTTP',
      roleArn: role.roleArn,
      environmentVariables: {
        AGENT_OBSERVABILITY_ENABLED: 'true',
        OTEL_PYTHON_DISTRO: 'aws_distro',
        OTEL_PYTHON_CONFIGURATOR: 'aws_configurator',
        OTEL_EXPORTER_OTLP_PROTOCOL: 'http/protobuf',
        // Strands の計測はループやツール呼び出しのIDを次元にするので、独自メトリクスが回ごとに増える（2.4万個まで増えた）。
        // ダッシュボードは AWS/Bedrock-AgentCore と MinorunAgent の名前空間を使うので、OTel のメトリクスは送らない。トレースとログは残す
        OTEL_METRICS_EXPORTER: 'none',
        // 質問と回答の本文をトレースに残す（既定では抜かれ、Evaluations も読めない）
        AWS_GENAI_CONTENT_EXTRACTION_OPT_OUT: 'true',
        MODEL_MAIN: 'global.anthropic.claude-sonnet-5-5',
        // on のあいだ回答は Claude API（Max プランの API クレジット）を先に使う。off で Bedrock だけに戻す
        ANTHROPIC_PRIMARY: 'on',
        MODEL_MAIN_API: 'claude-sonnet-5-5',
        // Claude API のクレジット（期限の近い順に使う）。中身は claude-credits.ts
        CLAUDE_CREDITS: CLAUDE_CREDITS_ENV,
        CREDIT_RESET_DAY: process.env.CREDIT_RESET_DAY ?? '3',
        MODEL_AUX: 'global.anthropic.claude-haiku-5-5',
        BEDROCK_PROFILES: profiles.env(),
        MAIN_EFFORT: 'low',
        TOOLS_GATEWAY_URL: props.toolsGateway.mcpUrl,
        KNOWLEDGE_BUCKET: props.knowledgeBucketName,
        MEMORY_ID: memory.attrMemoryId,
        LOG_TABLE: log.tableName,
        ASSET_BASE: '/assets',
        UPLOAD_BUCKET: this.uploadBucket.bucketName,
        SLIDES_RUNTIME: props.slides.runtimeArn,
        SLIDES_TABLE: props.slides.tableName,
        SLIDES_BUCKET: props.slides.bucketName,
        // 2026-11-25 に上げた（使いたい人を断らない側へ。会場の Wi-Fi は大勢が同じ IP になる）
        SLIDES_USER_DAILY: '5',
        // 2026-12-23 に 200 から下げた（大きな催しが終わったあとの費用の天井。1本 約 $2.5 で、12/19 の当日も8本だった）
        SLIDES_TOTAL_DAILY: '10',
        SLIDES_GUEST_DAILY: '2',
        SLIDES_IP_DAILY: '30',
        // 回数を数えない利用者（ログインした人のハッシュのカンマ区切り。運営者のテスト用）
        SLIDES_UNLIMITED: process.env.SLIDES_UNLIMITED ?? '',
        BRAVE_WORKLOAD: braveWorkload.name,
      },
    };
    // V1 は切り戻し用に現行イメージを固定し、V2 と保存先・実行権限を共有する。
    const legacyImage = this.node.tryGetContext('runtimeV1Image') ?? process.env.RUNTIME_V1_IMAGE ?? image.imageUri;
    const active = this.node.tryGetContext('runtimeActive');
    if (!legacyImage || !['V1', 'V2'].includes(active)) throw new Error('runtimeV1Image と runtimeActive (V1/V2) が必要です');
    this.legacyRuntime = new agentcore.CfnRuntime(this, 'Runtime', {
      ...runtimeProps,
      agentRuntimeArtifact: { containerConfiguration: { containerUri: legacyImage } },
    });
    this.runtimeV2 = new agentcore.CfnRuntime(this, 'RuntimeV2', {
      ...runtimeProps, agentRuntimeName: 'minorun_agent_v2', platformVersion: 'V2',
    });
    this.runtime = active === 'V2' ? this.runtimeV2 : this.legacyRuntime;

    // トレースのログは180日（2026-10-25 決定）。ロググループは Runtime を作った瞬間に
    // AgentCore が自分で作る（既定30日）ため、CDK からは作れない。できた後に保持期間だけ設定する。
    for (const [id, runtime] of [['RuntimeLogRetention', this.legacyRuntime], ['RuntimeV2LogRetention', this.runtimeV2]] as const) {
      const logGroupName = `/aws/bedrock-agentcore/runtimes/${runtime.attrAgentRuntimeId}-DEFAULT`;
      const retention = {
        service: 'CloudWatchLogs',
        action: 'putRetentionPolicy',
        parameters: { logGroupName, retentionInDays: logs.RetentionDays.SIX_MONTHS },
        physicalResourceId: cr.PhysicalResourceId.of(logGroupName),
      };
      new cr.AwsCustomResource(this, id, {
        onCreate: retention,
        onUpdate: retention,
        policy: cr.AwsCustomResourcePolicy.fromStatements([new iam.PolicyStatement({
          actions: ['logs:PutRetentionPolicy'],
          resources: [`arn:${this.partition}:logs:${this.region}:${this.account}:log-group:/aws/bedrock-agentcore/runtimes/*`],
        })]),
        installLatestAwsSdk: false,
      });

    }
    new cdk.CfnOutput(this, 'RuntimeV2Arn', { value: this.runtimeV2.attrAgentRuntimeArn });
    new cdk.CfnOutput(this, 'RuntimeV1Arn', { value: this.legacyRuntime.attrAgentRuntimeArn });
    new cdk.CfnOutput(this, 'RuntimeArn', { value: this.runtime.attrAgentRuntimeArn });
  }
}
