import { Node } from 'constructs';

// vCPUs and a conservative floor for the memory ECS registers, per supported type.
const INSTANCE_TYPES: Record<string, { vcpus: number; registeredMiB: number }> = {
  'c8g.8xlarge': { vcpus: 32, registeredMiB: 62_000 },
};

export interface CampaignConfig {
  campaignId: string;
  account: string;
  region: string;
  instanceType: string;
  vpcId?: string;
  subnetIds: string[];
  spotMaxVcpus: number;
  onDemandMaxVcpus: number;
  jobMemoryMiB: number;
  budgetSeconds: number;
  wallGuardSeconds: number;
  killGraceSeconds: number;
  jobTimeoutSeconds: number;
  jobAttempts: number;
  resultsExpirationDays: number;
  hardCapUsd: number;
  alertEmail: string;
  imageDigest?: string;
}

export function loadConfig(node: Node): CampaignConfig {
  const get = <T>(key: string, fallback?: T): T => {
    const value = node.tryGetContext(key);
    return (value === undefined || value === null || value === '' ? fallback : value) as T;
  };
  const list = (value: unknown): string[] =>
    Array.isArray(value) ? value.map(String) : String(value ?? '').split(',').map((s) => s.trim()).filter(Boolean);

  const cfg: CampaignConfig = {
    campaignId: String(get<string>('campaignId')),
    account: String(get('account', '000000000000')),
    region: String(get('region', 'us-east-2')),
    instanceType: String(get('instanceType', 'c8g.8xlarge')),
    vpcId: get<string | undefined>('vpcId'),
    subnetIds: list(get('subnetIds', [])),
    spotMaxVcpus: Number(get('spotMaxVcpus', 1000)),
    onDemandMaxVcpus: Number(get('onDemandMaxVcpus', 1000)),
    // {PLACEHOLDER} memory per 1-vCPU job: calibrate from peak_rss_mb in a pilot, then set jobMemoryMiB.
    jobMemoryMiB: Number(get('jobMemoryMiB', 1792)),
    budgetSeconds: Number(get('budgetSeconds', 600)),
    wallGuardSeconds: Number(get('wallGuardSeconds', 840)),
    killGraceSeconds: Number(get('killGraceSeconds', 30)),
    jobTimeoutSeconds: Number(get('jobTimeoutSeconds', 900)),
    jobAttempts: Number(get('jobAttempts', 3)),
    resultsExpirationDays: Number(get('resultsExpirationDays', 30)),
    hardCapUsd: Number(get('hardCapUsd', 100)),
    alertEmail: String(get('alertEmail', '')),
    imageDigest: get<string | undefined>('imageDigest'),
  };
  validate(cfg);
  return cfg;
}

function validate(cfg: CampaignConfig): void {
  if (!/^[a-z0-9][a-z0-9-]{2,40}$/.test(cfg.campaignId)) {
    throw new Error('campaignId is required: 3-41 chars of [a-z0-9-]');
  }
  if (!/^\d{12}$/.test(cfg.account)) {
    throw new Error('account must be a 12-digit account id (-c account=...)');
  }
  if (cfg.region !== 'us-east-2') {
    throw new Error('region must be us-east-2');
  }
  const type = INSTANCE_TYPES[cfg.instanceType];
  if (!type) {
    throw new Error(`unsupported instanceType ${cfg.instanceType}; add it to INSTANCE_TYPES`);
  }
  if (cfg.budgetSeconds >= cfg.wallGuardSeconds) {
    throw new Error('budgetSeconds must be below wallGuardSeconds');
  }
  if (cfg.wallGuardSeconds + cfg.killGraceSeconds + 20 > cfg.jobTimeoutSeconds) {
    throw new Error('jobTimeoutSeconds must exceed wallGuardSeconds + killGraceSeconds + 20 (upload margin)');
  }
  if (cfg.jobAttempts < 1 || cfg.jobAttempts > 10) {
    throw new Error('jobAttempts must be in 1..10');
  }
  if (type.vcpus * cfg.jobMemoryMiB > type.registeredMiB) {
    throw new Error('vCPUs x jobMemoryMiB exceeds the memory ECS registers for the instance type');
  }
  if (cfg.hardCapUsd <= 0) {
    throw new Error('hardCapUsd must be positive');
  }
  if (!cfg.alertEmail) {
    throw new Error('alertEmail is required (-c alertEmail=...)');
  }
  if (cfg.imageDigest !== undefined) {
    if (!/^sha256:[0-9a-f]{64}$/.test(cfg.imageDigest)) {
      throw new Error('imageDigest must look like sha256:<64 hex>');
    }
    // The default VPC is passed in, never looked up, so synth works offline and never touches the account.
    if (!cfg.vpcId || !/^vpc-[0-9a-f]+$/.test(cfg.vpcId)) {
      throw new Error('vpcId (default VPC id) is required with imageDigest');
    }
    if (cfg.subnetIds.length === 0 || cfg.subnetIds.some((id) => !/^subnet-[0-9a-f]+$/.test(id))) {
      throw new Error('subnetIds (one default subnet per AZ of the region) are required with imageDigest');
    }
  }
}
