export const MAX_RETENTION_DAYS = 3650;

export const isRetentionDays = (days: number): boolean =>
  Number.isInteger(days) && days >= 1 && days <= MAX_RETENTION_DAYS;
