let authorization = "";
const status = document.getElementById("status");
async function load(path) {
  const response = await fetch(path, {headers: {Authorization: authorization}});
  if (!response.ok) throw new Error("Request failed: " + response.status);
  return response.json();
}
document.getElementById("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const username = document.getElementById("username").value;
  const password = document.getElementById("password").value;
  authorization = "Basic " + btoa(username + ":" + password);
  try {
    const rows = await load("/api/ops/conversations");
    const queue = document.getElementById("queue");
    queue.replaceChildren();
    status.textContent = rows.length + " conversations";
    for (const row of rows) {
      const button = document.createElement("button");
      button.textContent = row.awb + " · " + row.state;
      button.onclick = () => {
        const detail = document.getElementById("detail");
        const pre = document.createElement("pre");
        pre.textContent = JSON.stringify(row.events, null, 2);
        const takeover = document.createElement("button");
        takeover.textContent = "Take over";
        takeover.onclick = async () => {
          const response = await fetch("/api/ops/conversations/" + row.id + "/takeover", {
            method: "POST", headers: {Authorization: authorization}
          });
          status.textContent = response.ok ? "Takeover active" : "Takeover failed: " + response.status;
        };
        detail.replaceChildren(pre, takeover);
      };
      queue.append(button);
    }
    document.getElementById("outbox").textContent = JSON.stringify(await load("/api/ops/outbox"), null, 2);
  } catch (error) {
    status.textContent = error.message;
  }
});

let conversationId = "";
document.getElementById("sync").onclick = async () => {
  try {
    const result = await post("/api/ops/sync", {});
    status.textContent = "Sync " + result.state + ". Reload the queue to see results.";
  } catch (error) { status.textContent = error.message; }
};
async function post(path, body) {
  const response = await fetch(path, {method: "POST", headers: {
    Authorization: authorization, "Content-Type": "application/json"
  }, body: JSON.stringify(body)});
  if (!response.ok) throw new Error("Request failed: " + response.status);
  return response.json();
}
function bubble(text, sender) {
  const line = document.createElement("p");
  line.className = sender;
  line.textContent = text;
  document.getElementById("chat").append(line);
}
document.getElementById("start").onsubmit = async (event) => {
  event.preventDefault();
  try {
    const result = await post("/api/ops/simulator/start", {awb: document.getElementById("awb").value});
    conversationId = result.conversation_id;
    document.getElementById("chat").replaceChildren();
    result.messages.forEach(message => {
      bubble(message.text, "agent");
      if (document.getElementById("read-aloud").checked && "speechSynthesis" in window) {
        const utterance = new SpeechSynthesisUtterance(message.text);
        utterance.lang = document.getElementById("speech-language").value;
        window.speechSynthesis.speak(utterance);
      }
    });
    document.getElementById("inspector").textContent = "Conversation " + conversationId;
  } catch (error) { status.textContent = error.message; }
};
document.getElementById("send").onsubmit = async (event) => {
  event.preventDefault();
  if (!conversationId) return;
  const input = document.getElementById("message");
  const text = input.value;
  try {
    const result = await post("/api/ops/simulator/" + conversationId + "/messages", {text});
    bubble(text, "customer");
    result.messages.forEach(message => bubble(message.text, "agent"));
    input.value = "";
    document.getElementById("inspector").textContent = JSON.stringify(await load("/api/ops/outbox"), null, 2);
  } catch (error) { status.textContent = error.message; }
};

document.getElementById("listen").onclick = () => {
  const voiceStatus = document.getElementById("voice-status");
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!document.getElementById("consent").checked || !conversationId) {
    voiceStatus.textContent = "Start a conversation and consent first.";
    return;
  }
  if (!SpeechRecognition) {
    voiceStatus.textContent = "Speech recognition is unavailable in this browser.";
    return;
  }
  const recognition = new SpeechRecognition();
  recognition.lang = document.getElementById("speech-language").value;
  recognition.interimResults = false;
  recognition.onstart = () => { voiceStatus.textContent = "Listening…"; };
  recognition.onerror = () => { voiceStatus.textContent = "Microphone or speech service unavailable."; };
  recognition.onresult = () => {
    document.getElementById("message").value = recognition.results[0][0].transcript;
    voiceStatus.textContent = "Review the transcript and send it through the chat.";
  };
  recognition.start();
};
