/**
 * Cloudflare Worker — Tax File Receiver
 *
 * Deploy this worker on Cloudflare. It accepts POST requests containing
 * tax files and forwards them to this Linux server via a webhook URL.
 *
 * Environment variables to set in your Cloudflare Worker dashboard:
 *   WEBHOOK_URL   = https://your-server-or-tunnel/intake   (where this machine listens)
 *   API_SECRET    = a shared secret to authenticate requests
 */

export default {
  async fetch(request, env) {
    if (request.method !== "POST") {
      return new Response("Method not allowed", { status: 405 });
    }

    const secret = request.headers.get("X-API-Secret");
    if (secret !== env.API_SECRET) {
      return new Response("Unauthorized", { status: 401 });
    }

    const contentType = request.headers.get("Content-Type") || "";
    let filename = request.headers.get("X-Filename") || `tax_${Date.now()}.dat`;
    let fileBytes;

    if (contentType.includes("multipart/form-data")) {
      const form = await request.formData();
      const file = form.get("file");
      if (!file || typeof file === "string") {
        return new Response("No file in form", { status: 400 });
      }
      filename = file.name || filename;
      fileBytes = await file.arrayBuffer();
    } else {
      fileBytes = await request.arrayBuffer();
    }

    // Forward to the local intake server on this machine
    const payload = {
      filename,
      content: Array.from(new Uint8Array(fileBytes)),  // base64 alternative
      received_at: new Date().toISOString(),
    };

    const resp = await fetch(env.WEBHOOK_URL, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-API-Secret": env.API_SECRET,
      },
      body: JSON.stringify(payload),
    });

    if (!resp.ok) {
      return new Response(`Intake server error: ${resp.status}`, { status: 502 });
    }

    return new Response(
      JSON.stringify({ status: "received", filename }),
      { headers: { "Content-Type": "application/json" } }
    );
  },
};
