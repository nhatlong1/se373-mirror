/**
 * Environment configuration for BizCare Helpdesk
 */
export const ENV = {
  USE_MOCK: process.env.NEXT_PUBLIC_USE_MOCK === "true",
  API_BASE_URL: process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000",
  DEFAULT_WORKSPACE_ID: process.env.NEXT_PUBLIC_DEFAULT_WORKSPACE_ID || "ws-bizcare-default",
};
