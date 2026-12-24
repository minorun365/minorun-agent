import * as cdk from 'aws-cdk-lib';
import * as bedrock from 'aws-cdk-lib/aws-bedrock';
import * as iam from 'aws-cdk-lib/aws-iam';
import type { Construct } from 'constructs';

// このアプリ専用の推論プロファイル（application inference profile。2026-12-04）。
// 部品ごとに1つ作り、Bedrock を呼ぶときだけ modelId をこの ARN に差し替える（環境変数 BEDROCK_PROFILES）。
// CloudWatch の AWS/Bedrock にプロファイルの ID で別に載るので、同じアカウントの別作業（評価・知識づくり・ほかのアプリ）と
// 混ざらない。タグ app=minorun-agent・part=<部品> は Cost Explorer のコスト配分タグにも使える。
// 監視ページ（infra/lambda/usage-page/bedrock_profiles.py）は名前が PREFIX で始まるプロファイルを一覧から引いて数える。
export const PROFILE_PREFIX = 'minorun-agent-';

// 元にする推論プロファイル（global / us）。記録と単価はこの名前のまま引く
export type SourceModel =
  | 'global.anthropic.claude-sonnet-5-5'
  | 'global.anthropic.claude-haiku-5-5'
  | 'global.anthropic.claude-opus-5-5'
  | 'us.amazon.ergo-1.0';

/** 使うモデルだけを呼べるようにする resources。モデルを替えたら、渡す名前もここへ合わせる */
export const modelArns = (stack: cdk.Stack, models: SourceModel[]): string[] => models.flatMap((model) => [
  `arn:${stack.partition}:bedrock:*::foundation-model/${model.replace(/^(global|us)\./, '')}`,
  `arn:${stack.partition}:bedrock:*:${stack.account}:inference-profile/${model}`,
]);

export class BedrockProfiles {
  private readonly map: Record<string, string> = {};
  readonly arns: string[] = [];

  constructor(private readonly scope: cdk.Stack, private readonly part: string) {}

  /** model を呼ぶ部品のプロファイルを作り、その ARN を返す。名前は minorun-agent-<part>-<種類> */
  add(id: string, model: SourceModel, kind: string): string {
    const profile = new bedrock.CfnApplicationInferenceProfile(this.scope as Construct, id, {
      inferenceProfileName: `${PROFILE_PREFIX}${this.part}-${kind}`,
      // 説明は英数字と区切りだけ受け付ける（CloudFormation の検証 F3031）
      description: `minorun-agent ${this.part} ${kind} calls to ${model}`,
      modelSource: {
        copyFrom: `arn:${this.scope.partition}:bedrock:${this.scope.region}:${this.scope.account}:inference-profile/${model}`,
      },
      tags: [{ key: 'app', value: 'minorun-agent' }, { key: 'part', value: `${this.part}-${kind}` }],
    });
    this.map[model] = profile.attrInferenceProfileArn;
    this.arns.push(profile.attrInferenceProfileArn);
    return profile.attrInferenceProfileArn;
  }

  /** 環境変数 BEDROCK_PROFILES の値（元のモデル名→プロファイルの ARN の JSON） */
  env(): string {
    return this.scope.toJsonString(this.map);
  }

  /** プロファイル経由で呼ぶ権限。行き先のモデル（foundation-model・元の推論プロファイル）の権限は、各ロールの既存の文に任せる */
  grant(role: iam.IGrantable, actions = ['bedrock:InvokeModel', 'bedrock:InvokeModelWithResponseStream']) {
    role.grantPrincipal.addToPrincipalPolicy(new iam.PolicyStatement({ actions, resources: this.arns }));
  }
}
