import { NextResponse } from "next/server";
import { ChatRequestPayload } from "@/types";

/**
 * Next.js API route that proxies /api/chat/message to the FastAPI backend (port 8000).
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

    const backendUrl =
      process.env.BACKEND_API_URL ||
      process.env.NEXT_PUBLIC_API_BASE_URL ||
      "http://localhost:8000";

    const forwardHeaders: Record<string, string> = {
      "Content-Type": "application/json",
    };
    const widgetToken = req.headers.get("x-widget-session-token");
    if (widgetToken) {
      forwardHeaders["X-Widget-Session-Token"] = widgetToken;
    }
    const authorization = req.headers.get("authorization");
    if (authorization) {
      forwardHeaders["Authorization"] = authorization;
    }

    try {
      const response = await fetch(`${backendUrl}/api/chat/message`, {
        method: "POST",
        headers: forwardHeaders,
        body: JSON.stringify(body),
      });

      if (response.ok) {
        const data = await response.json();
        return NextResponse.json(data);
      }

      const errorText = await response.text();
      console.error("Backend error response:", response.status, errorText);
      try {
        const parsedError = JSON.parse(errorText);
        return NextResponse.json(parsedError, { status: response.status });
      } catch {
        return NextResponse.json(
          { error: `Backend API error: ${response.status}` },
          { status: response.status }
        );
      }
    } catch (fetchError) {
      console.error("Failed to connect to backend at", backendUrl, fetchError);
      return NextResponse.json(
        {
          reply:
            "Dạ, hiện chưa kết nối được máy chủ AI backend (cổng 8000). Anh/chị vui lòng kiểm tra xem backend đã được khởi động chưa nhé ạ.",
          timestamp: new Date().toISOString(),
          run_id: `run-${Date.now()}`,
          tool_calls_count: 0,
        },
        { status: 200 }
      );
    }
  } catch (error) {
    console.error("API /chat/message error:", error);
    return NextResponse.json({ error: "Lỗi máy chủ" }, { status: 500 });
  }
}
