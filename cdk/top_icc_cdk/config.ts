import { Node } from 'constructs';

// vCPUs and a conservative floor for the memory ECS registers, per supported type.
const INSTANCE_TYPES: Record<string, { vcpus: number; registeredMiB: number }> = {
  'c8g.8xlarge': { vcpus: 32, registeredMiB: 62_000 },
};

const APPROVED_TOTAL_VCPUS = 700;

export interface CampaignConfig {
  campaignId: string;
  account: string;
  region: string;
  instanceType: string;
  spotMaxVcpus: number;
  onDemandMaxVcpus: number;
  jobMemoryMiB: number;
  cpuBudgetSeconds: number;
  wallGuardSeconds: number;
  killGraceSeconds: number;
  jobTimeoutSeconds: number;
  hardCapUsd: number;
  alertEmail: string;
  imageDigest?: string;
  vpcId?: string;
}

export function loadConfig(node: Node): CampaignConfig {
  const get = <T>(key: string, fallback?: T): T => {
    const value = node.tryGetContext(key);
    return (value === undefined || value === null ? fallback : value) as T;
  };

  const cfg: CampaignConfig = {
    campaignId: String(get<string>('campaignId')),
    account: String(get('account', '000000000000')),
    region: String(get('region', 'us-east-2')),
    instanceType: String(get('instanceType', 'c8g.8xlarge')),
    spotMaxVcpus: Number(get('spotMaxVcpus', 400)),
    onDemandMaxVcpus: Number(get('onDemandMaxVcpus', 300)),
    jobMemoryMiB: Number(get('jobMemoryMiB', 1792)),
    cpuBudgetSeconds: Number(get('cpuBudgetSeconds', 600)),
    wallGuardSeconds: Number(get('wallGuardSeconds', 900)),
    killGraceSeconds: Number(get('killGraceSeconds', 30)),
    jobTimeoutSeconds: Number(get('jobTimeoutSeconds', 1200)),
    hardCapUsd: Number(get('hardCapUsd', 100)),
    alertEmail: String(get('alertEmail', '')),
    imageDigest: get<string | undefined>('imageDigest'),
    vpcId: get<string | undefined>('vpcId'),
  };
  validate(cfg, Number(get('totalMaxVcpus', APPROVED_TOTAL_VCPUS)));
  return cfg;
}

function validate(cfg: CampaignConfig, totalMaxVcpus: number): void {
  if (!cfg.campaignId || cfg.campaignId === 'undefined') {
    throw new Error('campaignId is required');
  }
  if (cfg.region !== 'us-east-2') {
    throw new Error('region must be us-east-2');
  }
  const type = INSTANCE_TYPES[cfg.instanceType];
  if (!type) {
    throw new Error(`unsupported instanceType ${cfg.instanceType}; add it to INSTANCE_TYPES`);
  }
  if (cfg.cpuBudgetSeconds >= cfg.wallGuardSeconds) {
    throw new Error('cpuBudgetSeconds must be below wallGuardSeconds');
  }
  if (cfg.wallGuardSeconds + cfg.killGraceSeconds + 150 > cfg.jobTimeoutSeconds) {
    throw new Error('jobTimeoutSeconds must exceed wallGuardSeconds + killGraceSeconds + 150');
  }
  if (cfg.spotMaxVcpus + cfg.onDemandMaxVcpus > totalMaxVcpus) {
    throw new Error('spotMaxVcpus + onDemandMaxVcpus exceeds totalMaxVcpus');
  }
  if (type.vcpus * cfg.jobMemoryMiB > type.registeredMiB) {
    throw new Error('vCPUs x jobMemoryMiB exceeds the memory ECS registers for the instance type');
  }
  if (cfg.hardCapUsd <= 0) {
    throw new Error('hardCapUsd must be positive');
  }
  if (!cfg.alertEmail) {
    throw new Error('alertEmail is required');
  }
  if (cfg.imageDigest !== undefined && !cfg.imageDigest.startsWith('sha256:')) {
    throw new Error('imageDigest must look like sha256:<hex>');
  }
}
