// Calls to the server.

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

const UNREACHABLE =
  "The chat server cannot be reached. If you connect through SSH, check that the command is still running.";

export async function request(method, path, body, signal) {
  let response;
  try {
    response = await fetch(`/api/${path}`, {
      method,
      signal,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body && JSON.stringify(body),
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiError(UNREACHABLE, 0);
  }
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    throw new ApiError(
      typeof detail === "string" ? detail : "The server could not do that. Its log has the details.",
      response.status,
    );
  }
  return response;
}

const json = async (...args) => (await request(...args)).json();

export const status = () => json("GET", "status");
export const listChats = () => json("GET", "conversations");
export const getChat = (id) => json("GET", `conversations/${id}`);
export const createChat = (title) => json("POST", "conversations", { title });
export const renameChat = (id, title) => json("PATCH", `conversations/${id}`, { title });
export const deleteChat = (id) => request("DELETE", `conversations/${id}`);
export const stopAnswer = (id) => request("POST", `conversations/${id}/stop`);
