"use client";

import { useMutation, UseMutationOptions } from "@tanstack/react-query";
import { chatService } from "@/services/chatService";
import { ChatPartialCallback, ChatStatusCallback } from "@/services/apiChatClient";
import { ChatRequestPayload, ChatResponsePayload } from "@/types";

export const chatMutationKeys = {
  all: ["chat"] as const,
  sendMessage: () => [...chatMutationKeys.all, "sendMessage"] as const,
};

export type SendMessageVariables = {
  payload: ChatRequestPayload;
  /** Abort signal so an in-flight answer can be interrupted from the widget */
  signal?: AbortSignal;
  /** Optional SSE status progress callback emitted while the backend orchestrator runs */
  onStatus?: ChatStatusCallback;
  /** Optional SSE partial-reply callback emitted as multi-intent groups complete */
  onPartial?: ChatPartialCallback;
};

export type UseSendMessageOptions = Omit<
  UseMutationOptions<ChatResponsePayload, Error, SendMessageVariables>,
  "mutationFn"
>;

/**
 * Custom TanStack Query mutation hook for calling `chatService.sendMessage`.
 * 
 * Manages all asynchronous states for the API call:
 * - `isLoading` / `isPending`: true while the request is in-flight (đang chờ phản hồi)
 * - `isSuccess`: true when the API call resolved successfully (gửi thành công)
 * - `isError`: true when the API call failed (xảy ra lỗi)
 * - `error`: details of the error thrown by the service
 * - `data`: the response payload from the service
 * - `status`: 'idle' | 'pending' | 'error' | 'success'
 * - `mutate` / `mutateAsync`: trigger the API call
 * - `reset`: reset mutation state back to idle
 */
export function useSendMessage(options?: UseSendMessageOptions) {
  const mutation = useMutation({
    mutationKey: chatMutationKeys.sendMessage(),
    mutationFn: ({ payload, signal, onStatus, onPartial }: SendMessageVariables) =>
      chatService.sendMessage(payload, signal, onStatus, onPartial),
    ...options,
  });

  return {
    ...mutation,
    isLoading: mutation.isPending,
  };
}
