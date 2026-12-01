export function getHostedBillingUrl(value: unknown, expectedHost: string | undefined, error: string) {
  if (typeof value !== "string") throw new Error(error);
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new Error(error);
  }
  if (url.protocol !== "https:" || url.hostname !== expectedHost || url.username || url.password || (url.port && url.port !== "443")) {
    throw new Error(error);
  }
  return url.href;
}

export function openHostedBillingPage(value: unknown, expectedHost: string | undefined, error: string) {
  window.location.assign(getHostedBillingUrl(value, expectedHost, error));
}
