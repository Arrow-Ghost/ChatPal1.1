// Initialize Socket.IO connection
const socket = io();

// DOM elements
const chatContainer = document.getElementById("chatContainer");
const currentUserSpan = document.getElementById("currentUser");
const userCountSpan = document.getElementById("userCount");
const messagesContainer = document.getElementById("messages");
const messageForm = document.getElementById("messageForm");
const messageInput = document.getElementById("messageInput");
const typingIndicator = document.getElementById("typingIndicator");
const roomsList = document.getElementById("roomsList");
const createRoomBtn = document.getElementById("createRoomBtn");

// State variables
let currentUsername = "";
let typingTimer = null;
let isTyping = false;
let currentRoomId = null; // numeric id
let rooms = [];

// Event Listeners
messageForm.addEventListener("submit", handleSendMessage);
messageInput.addEventListener("input", handleTyping);
if (createRoomBtn) {
  createRoomBtn.addEventListener("click", onCreateRoom);
}

// Socket.IO event listeners
socket.on("connect", () => {
  console.log("Connected to server");
});

socket.on("disconnect", () => {
  console.log("Disconnected from server");
});

socket.on("user_count_update", (data) => {
  updateUserCount(data.user_count);
});

socket.on("user_joined", (data) => {
  addSystemMessage(data.message);
  updateUserCount(data.user_count);
});

socket.on("user_left", (data) => {
  addSystemMessage(`${data.username} left the chat`);
  updateUserCount(data.user_count);
});

socket.on("receive_message", (data) => {
  addMessage(data, data.username === currentUsername);
  scrollToBottom();
});

socket.on("user_typing", (data) => {
  showTypingIndicator(data.username, data.is_typing);
});

// Functions

function handleSendMessage(e) {
  e.preventDefault();
  const message = messageInput.value.trim();

  if (message) {
    socket.emit("send_message", {
      message: message,
      room_id: currentRoomId || 1,
    });
    messageInput.value = "";
    scrollToBottom();
  }
}

function handleTyping() {
  if (!isTyping) {
    isTyping = true;
    socket.emit("typing", { is_typing: true });
  }

  // Clear existing timer
  clearTimeout(typingTimer);

  // Set new timer to stop typing indicator
  typingTimer = setTimeout(() => {
    if (isTyping) {
      isTyping = false;
      socket.emit("typing", { is_typing: false });
    }
  }, 1000);
}

function addMessage(data, isOwn) {
  const messageDiv = document.createElement("div");
  messageDiv.className = `message ${isOwn ? "own" : "other"}`;

  const messageHeader = document.createElement("div");
  messageHeader.className = "message-header";
  messageHeader.innerHTML = `
        <span class="username">${data.username}</span>
        <span class="timestamp">${data.timestamp}</span>
    `;

  const messageContent = document.createElement("div");
  messageContent.className = "message-content";
  messageContent.textContent = data.message;

  messageDiv.appendChild(messageHeader);
  messageDiv.appendChild(messageContent);

  messagesContainer.appendChild(messageDiv);
}

function addSystemMessage(message) {
  const systemDiv = document.createElement("div");
  systemDiv.className = "system-message";
  systemDiv.textContent = message;

  messagesContainer.appendChild(systemDiv);
  scrollToBottom();
}

function showTypingIndicator(username, isTyping) {
  if (isTyping) {
    typingIndicator.textContent = `${username} is typing...`;
    typingIndicator.classList.remove("hidden");
  } else {
    typingIndicator.classList.add("hidden");
  }
}

function updateUserCount(count) {
  userCountSpan.textContent = `${count} user${count !== 1 ? "s" : ""} online`;
}

function scrollToBottom() {
  messagesContainer.scrollTop = messagesContainer.scrollHeight;
}

// Keyboard shortcuts
document.addEventListener("keydown", (e) => {
  // Focus message input when typing (except when in input fields)
  if (e.key !== "Enter" && e.key !== "Tab" && e.key !== "Escape") {
    const activeElement = document.activeElement;
    if (activeElement !== messageInput) {
      messageInput.focus();
    }
  }

  // Send message with Enter key (but allow Shift+Enter for new lines if needed)
  if (
    e.key === "Enter" &&
    !e.shiftKey &&
    document.activeElement === messageInput
  ) {
    e.preventDefault();
    handleSendMessage(e);
  }
});

// Auto-scroll when new messages arrive
const observer = new MutationObserver(() => {
  scrollToBottom();
});

observer.observe(messagesContainer, {
  childList: true,
  subtree: true,
});

// Handle page visibility change
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    scrollToBottom();
  }
});

// Add some initial styling and functionality
document.addEventListener("DOMContentLoaded", () => {
  // Set current user from server and join immediately
  currentUsername = window.CURRENT_USER || "";
  if (currentUsername) {
    currentUserSpan.textContent = currentUsername;
    socket.emit("join", { username: currentUsername, room_id: 1 });
    // Load rooms then select general
    refreshRooms().then(() => switchRoom(1));
    messageInput.focus();
  }
});

// Handle window resize
window.addEventListener("resize", () => {
  scrollToBottom();
});

// Rooms UI and API helpers
async function refreshRooms() {
  try {
    const res = await fetch("/api/rooms");
    if (!res.ok) return;
    const data = await res.json();
    rooms = data.rooms || [];
    renderRooms();
  } catch (e) {
    console.error(e);
  }
}

function renderRooms() {
  roomsList.innerHTML = "";
  rooms.forEach((r) => {
    const item = document.createElement("div");
    item.className = "room-item" + (currentRoomId === r.id ? " active" : "");
    const left = document.createElement("div");
    left.textContent = r.name;
    const actions = document.createElement("div");
    actions.className = "room-actions";
    const joinBtn = document.createElement("button");
    joinBtn.textContent = r.joined ? "Leave" : "Join";
    joinBtn.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      await (r.joined ? leaveRoom(r.id) : joinRoom(r.id));
      refreshRooms();
      if (!r.joined && currentRoomId == null) {
        switchRoom(r.id);
      } else if (r.joined && currentRoomId === r.id) {
        // if leaving active room, switch to general
        switchRoom(1);
      }
    });
    actions.appendChild(joinBtn);

    item.appendChild(left);
    item.appendChild(actions);
    item.addEventListener("click", () => {
      if (r.joined) switchRoom(r.id);
    });
    roomsList.appendChild(item);
  });
}

async function joinRoom(roomId) {
  await fetch(`/api/rooms/${roomId}/join`, { method: "POST" });
}

async function leaveRoom(roomId) {
  await fetch(`/api/rooms/${roomId}/leave`, { method: "POST" });
}

async function switchRoom(roomId) {
  if (currentRoomId === roomId) return;
  const prev = currentRoomId;
  currentRoomId = roomId;
  socket.emit("switch_room", { prev_room_id: prev, room_id: roomId });
  // Load backlog for this room
  const res = await fetch(`/api/rooms/${roomId}/messages`);
  const data = await res.json();
  messagesContainer.innerHTML = "";
  (data.messages || []).forEach((m) =>
    addMessage(m, m.username === currentUsername)
  );
  renderRooms();
  scrollToBottom();
}

async function onCreateRoom() {
  const name = prompt("Room name:");
  if (!name) return;
  const res = await fetch("/api/rooms", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  if (res.ok) {
    await refreshRooms();
  } else {
    alert("Failed to create room");
  }
}
