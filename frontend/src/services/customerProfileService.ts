import { ENV } from "@/config/env";
import { CustomerProfileResponse, DeleteProfileResponse } from "@/types/customerProfile";
import { buildAuthHeaders, parseApiError } from "./apiClient";

const PROFILE_ERROR_OPTIONS = {
  includeFieldName: true,
  separator: " · ",
} as const;

export class CustomerProfileApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "CustomerProfileApiError";
    this.status = status;
  }
}

function buildProfileUrl(workspaceId: string, customerId: string): string {
  return `${ENV.API_BASE_URL}/api/v1/workspaces/${encodeURIComponent(workspaceId)}/customers/${encodeURIComponent(customerId)}/profile`;
}

async function requestProfile<T>(
  workspaceId: string,
  customerId: string,
  fallback: string,
  method: "GET" | "DELETE"
): Promise<T> {
  const response = await fetch(buildProfileUrl(workspaceId, customerId), {
    method,
    headers: buildAuthHeaders(workspaceId),
    cache: "no-store",
  });

  if (!response.ok) {
    throw new CustomerProfileApiError(
      await parseApiError(response, fallback, PROFILE_ERROR_OPTIONS),
      response.status
    );
  }

  return (await response.json()) as T;
}

export const customerProfileService = {
  getProfile(workspaceId: string, customerId: string): Promise<CustomerProfileResponse> {
    return requestProfile<CustomerProfileResponse>(
      workspaceId,
      customerId,
      "Không tải được hồ sơ khách hàng",
      "GET"
    );
  },

  deleteProfile(workspaceId: string, customerId: string): Promise<DeleteProfileResponse> {
    return requestProfile<DeleteProfileResponse>(
      workspaceId,
      customerId,
      "Xóa hồ sơ khách hàng thất bại",
      "DELETE"
    );
  },
};
