import { NextResponse } from "next/server";
import { ChatRequestPayload, ChatResponsePayload } from "@/types";

/**
 * Backend API Stub for POST /api/chat/message
 * Used when NEXT_PUBLIC_USE_MOCK=false and NEXT_PUBLIC_API_BASE_URL is empty
 */
export async function POST(req: Request) {
  try {
    const body: ChatRequestPayload = await req.json();

    if (!body.workspace_id || !body.session_id || !body.message) {
      return NextResponse.json(
        { error: "Thiếu trường bắt buộc: workspace_id, session_id, message" },
        { status: 400 }
      );
    }

    const responsePayload: ChatResponsePayload = {
      reply: `Dạ, đây là câu trả lời mẫu từ API giả /api/chat/message (workspace "${body.workspace_id}"). Khi có backend thật, câu này sẽ được thay bằng câu trả lời của trợ lý AI ạ.`,
      timestamp: new Date().toISOString(),
      run_id: `run-${Date.now()}`,
    };

    return NextResponse.json(responsePayload);
  } catch (error) {
    console.error("API /chat/message error:", error);
    return NextResponse.json(
      { error: "Lỗi máy chủ" },
      { status: 500 }
    );
  }
}
