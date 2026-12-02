export function getLocalTodayISO(): string {
  const now = new Date();
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

export function validateWebsiteUrl(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (trimmed.length > 200) {
    return 'Website URL must be 200 characters or fewer.';
  }
  if (/\s/.test(trimmed)) {
    return 'Website URL must not contain spaces.';
  }
  const leadingSchemeMatch = trimmed.match(/^([a-zA-Z][a-zA-Z0-9+.-]*):\/\//);
  let candidate: string;
  if (leadingSchemeMatch) {
    if (leadingSchemeMatch[1].toLowerCase() !== 'http' && leadingSchemeMatch[1].toLowerCase() !== 'https') {
      return 'Website URL must start with http:// or https://.';
    }
    candidate = trimmed;
  } else if (/^(?:javascript|data|vbscript|file|mailto):/i.test(trimmed)) {
    return 'Website URL must start with http:// or https://.';
  } else {
    candidate = `https://${trimmed}`;
  }
  try {
    const parsed = new URL(candidate);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return 'Website URL must start with http:// or https://.';
    }
    if (parsed.port) {
      const portNum = Number(parsed.port);
      if (!Number.isInteger(portNum) || portNum < 1 || portNum > 65535) {
        return 'Enter a valid website URL port (1-65535).';
      }
    }
    const host = parsed.hostname;
    if (!host || !host.includes('.') || host.startsWith('.') || host.endsWith('.') || host.includes('..')) {
      return 'Enter a valid website URL (e.g. https://example.com).';
    }
    const parts = host.split('.');
    const tld = parts[parts.length - 1];
    if (!/^(?:[a-zA-Z]{2,24}|xn--[a-zA-Z0-9]{2,})$/.test(tld)) {
      return 'Enter a valid website domain (e.g. https://example.com).';
    }
    const labelOk = parts.every((part) => /^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$/.test(part));
    if (!labelOk) {
      return 'Enter a valid website URL (e.g. https://example.com).';
    }
    return null;
  } catch {
    return 'Enter a valid website URL (e.g. https://example.com).';
  }
}

export function sanitizeWebsiteHref(raw?: string | null): string | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed || validateWebsiteUrl(trimmed) !== null) return null;
  return /^https?:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`;
}

