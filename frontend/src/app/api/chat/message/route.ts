import { NextResponse } from "next/server";
import { ChatRequestPayload, ChatResponsePayload } from "@/types";

/**
 * Backend API Stub for POST /api/chat/message
 * Used when NEXT_PUBLIC_USE_MOCK=false
 */
export async function POST(req: Request) {
  try {
    const body: ChatRequestPayload = await req.json();

    if (!body.workspace_id || !body.session_id || !body.message) {
      return NextResponse.json(
        { error: "Missing required fields: workspace_id, session_id, message" },
        { status: 400 }
      );
    }

    const responsePayload: ChatResponsePayload = {
      reply: `[BizCare Server API] Response for workspace "${body.workspace_id}": Thank you for your question "${body.message}". An agent is standing by.`,
      timestamp: new Date().toISOString(),
      run_id: `run-${Date.now()}`,
    };

    return NextResponse.json(responsePayload);
  } catch (error) {
    console.error("API /chat/message error:", error);
    return NextResponse.json(
      { error: "Internal Server Error" },
      { status: 500 }
    );
  }
}
