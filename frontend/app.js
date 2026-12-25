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
  authorization = "Basic " + btoa(Array.from(new TextEncoder().encode(username + ":" + password), byte => String.fromCharCode(byte)).join(""));
  try {
    const filter = document.getElementById("queue-state").value;
    const rows = await load("/api/ops/conversations" + (filter ? "?state=" + encodeURIComponent(filter) : ""));
    document.getElementById("poller").checked = (await load("/api/ops/poller")).enabled;
    document.getElementById("metrics").textContent = JSON.stringify(await load("/api/ops/metrics"), null, 2);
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
        const reveal = document.createElement("button");
        reveal.textContent = "Reveal transcript";
        const transcript = document.createElement("pre");
        reveal.onclick = async () => {
          if (transcript.textContent) {
            transcript.textContent = "";
            reveal.textContent = "Reveal transcript";
            return;
          }
          try {
            const result = await load("/api/ops/conversations/" + row.id + "/transcript");
            transcript.textContent = result.messages.map(message => message.role + ": " + message.text).join("\n");
            reveal.textContent = "Hide transcript";
          } catch (error) { status.textContent = error.message; }
        };
        const takeover = document.createElement("button");
        takeover.textContent = "Take over";
        takeover.onclick = async () => {
          const response = await fetch("/api/ops/conversations/" + row.id + "/takeover", {
            method: "POST", headers: {Authorization: authorization}
          });
          status.textContent = response.ok ? "Takeover active" : "Takeover failed: " + response.status;
        };
        const reply = document.createElement("input");
        reply.placeholder = "Operator reply";
        const sendReply = document.createElement("button");
        sendReply.textContent = "Send as operator";
        sendReply.onclick = async () => {
          try {
            await post("/api/ops/conversations/" + row.id + "/reply", {text: reply.value});
            status.textContent = "Operator reply sent";
            reply.value = "";
          } catch (error) { status.textContent = error.message; }
        };
        const handback = document.createElement("button");
        handback.textContent = "Hand back to automation";
        handback.onclick = async () => {
          try {
            await post("/api/ops/conversations/" + row.id + "/handback", {});
            status.textContent = "Handback complete";
          } catch (error) { status.textContent = error.message; }
        };
        const repair = document.createElement("button");
        repair.textContent = "Correct local synthetic booking";
        repair.onclick = async () => {
          try {
            status.textContent = (await post("/api/ops/conversations/" + row.id + "/repair-demo", {})).state;
          } catch (error) { status.textContent = error.message; }
        };
        const verify = document.createElement("button");
        verify.textContent = "Verify corrected TMS state";
        verify.onclick = async () => {
          try {
            status.textContent = "Correction verified: " + (await post(
              "/api/ops/conversations/" + row.id + "/verify-correction", {})).state;
          } catch (error) { status.textContent = error.message; }
        };
        detail.replaceChildren(pre, reveal, transcript, takeover, reply, sendReply, handback, repair, verify);
      };
      queue.append(button);
    }
    document.getElementById("outbox").textContent = JSON.stringify(await load("/api/ops/outbox"), null, 2);
  } catch (error) {
    status.textContent = error.message;
  }
});

let conversationId = "";
let seenOperatorReplies = 0;
let lastInspector = {};
document.getElementById("refresh-inspector").onclick = async () => {
  if (!conversationId) return;
  try {
    const current = await load("/api/ops/simulator/" + conversationId + "/inspector-status");
    lastInspector = {...lastInspector, ...current};
    document.getElementById("inspector").textContent = JSON.stringify(lastInspector, null, 2);
  } catch (error) { status.textContent = error.message; }
};
for (const [id, fault] of [["wrong-slot", "wrong_slot"], ["lost-ack", "lost_ack"], ["clear-fault", "none"]]) {
  document.getElementById(id).onclick = async () => {
    try {
      await post("/api/ops/demo/fault", {fault});
      status.textContent = "Local fault: " + fault;
    } catch (error) { status.textContent = error.message; }
  };
}
document.getElementById("poller").onchange = async event => {
  try {
    const result = await post("/api/ops/poller", {enabled: event.target.checked});
    event.target.checked = result.enabled;
    status.textContent = result.enabled ? "60-second polling enabled" : "Polling disabled";
  } catch (error) {
    event.target.checked = !event.target.checked;
    status.textContent = error.message;
  }
};
document.getElementById("recover").onclick = async () => {
  try { status.textContent = JSON.stringify(await post("/api/ops/recover", {})); }
  catch (error) { status.textContent = error.message; }
};
document.getElementById("reminders").onclick = async () => {
  try { status.textContent = JSON.stringify(await post("/api/ops/check-reminders", {})); }
  catch (error) { status.textContent = error.message; }
};
document.getElementById("refresh-outcomes").onclick = async () => {
  try {
    let result = await post("/api/ops/refresh-outcomes", {});
    while (result.state === "running") {
      status.textContent = "Outcome refresh running. Checked " + result.checked + ", errors " + result.errors + ".";
      await new Promise(resolve => setTimeout(resolve, 3000));
      result = await load("/api/ops/refresh-outcomes");
    }
    status.textContent = "Outcome refresh " + result.state + ". Checked " + result.checked + ", errors " + result.errors + ".";
    if (result.state === "complete") document.getElementById("metrics").textContent = JSON.stringify(await load("/api/ops/metrics"), null, 2);
  } catch (error) { status.textContent = error.message; }
};
document.getElementById("load-brands").onclick = async () => {
  try {
    const policies = await load("/api/ops/brands");
    const container = document.getElementById("brands");
    container.replaceChildren();
    for (const policy of policies) {
      const form = document.createElement("form");
      const title = document.createElement("strong");
      title.textContent = policy.brand;
      form.append(title);
      const tone = document.createElement("select");
      for (const name of ["neutral", "formal", "friendly"]) {
        const option = document.createElement("option");
        option.textContent = name;
        option.selected = name === policy.tone;
        tone.append(option);
      }
      form.append(tone);
      const checks = [];
      for (const action of ["reattempt", "address_update", "prepaid", "rto"]) {
        const label = document.createElement("label");
        const check = document.createElement("input");
        check.type = "checkbox";
        check.checked = policy.allowed_actions.includes(action);
        label.append(check, document.createTextNode(action));
        checks.push([action, check]);
        form.append(label);
      }
      const save = document.createElement("button");
      save.textContent = "Save";
      form.append(save);
      form.onsubmit = async event => {
        event.preventDefault();
        try {
          const response = await fetch("/api/ops/brands/" + encodeURIComponent(policy.brand), {
            method: "PUT", headers: {Authorization: authorization, "Content-Type": "application/json"},
            body: JSON.stringify({tone: tone.value, allowed_actions: checks.filter(([, c]) => c.checked).map(([a]) => a)})
          });
          if (!response.ok) throw new Error("Save failed: " + response.status);
          status.textContent = "Brand policy saved";
        } catch (error) { status.textContent = error.message; }
      };
      container.append(form);
    }
  } catch (error) { status.textContent = error.message; }
};
document.getElementById("operator-refresh").onclick = async () => {
  if (!conversationId) return;
  try {
    const result = await load("/api/ops/simulator/" + conversationId + "/operator-messages");
    result.messages.slice(seenOperatorReplies).forEach(message => bubble(message.text, "agent"));
    seenOperatorReplies = result.messages.length;
  } catch (error) { status.textContent = error.message; }
};
document.getElementById("sync").onclick = async () => {
  try {
    let result = await post("/api/ops/sync", {});
    while (result.state === "running") {
      status.textContent = "Sync running. Processed " + result.processed + ".";
      await new Promise(resolve => setTimeout(resolve, 3000));
      result = await load("/api/ops/sync");
    }
    status.textContent = "Sync " + result.state + ". Processed " + result.processed + ". Reload the queue to see results.";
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
  if (sender === "agent" && document.getElementById("read-aloud").checked && "speechSynthesis" in window) {
    const spoken = text.includes(": {") ? text.split(": {", 1)[0] : text;
    const utterance = new SpeechSynthesisUtterance(spoken);
    utterance.lang = document.getElementById("speech-language").value;
    window.speechSynthesis.speak(utterance);
  }
}
document.getElementById("start").onsubmit = async (event) => {
  event.preventDefault();
  try {
    const result = await post("/api/ops/simulator/start", {awb: document.getElementById("awb").value});
    conversationId = result.conversation_id;
    seenOperatorReplies = 0;
    lastInspector = {};
    document.getElementById("chat").replaceChildren();
    result.messages.forEach(message => bubble(message.text, "agent"));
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
    lastInspector = result.inspector || {};
    document.getElementById("inspector").textContent = JSON.stringify(lastInspector, null, 2);
  } catch (error) { status.textContent = error.message; }
};

document.getElementById("listen").onclick = async () => {
  const voiceStatus = document.getElementById("voice-status");
  if (!document.getElementById("consent").checked || !conversationId) {
    voiceStatus.textContent = "Start a conversation and consent first.";
    return;
  }
  const voiceConversation = conversationId;
  try {
    const eligibility = await load("/api/ops/simulator/" + voiceConversation + "/voice-eligibility");
    if (!eligibility.eligible) {
      voiceStatus.textContent = "Voice is unavailable for this conversation.";
      return;
    }
  } catch (error) {
    voiceStatus.textContent = "Could not verify voice eligibility.";
    return;
  }
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    voiceStatus.textContent = "Speech recognition is unavailable in this browser.";
    return;
  }
  const recognition = new SpeechRecognition();
  recognition.lang = document.getElementById("speech-language").value;
  recognition.interimResults = false;
  recognition.onstart = () => { voiceStatus.textContent = "Listening…"; };
  let eligibilityTimer;
  const cleanup = () => clearInterval(eligibilityTimer);
  recognition.onend = cleanup;
  recognition.onerror = () => {
    cleanup();
    voiceStatus.textContent = "Microphone or speech service unavailable.";
  };
  recognition.onresult = async () => {
    cleanup();
    try {
      const eligibility = await load("/api/ops/simulator/" + voiceConversation + "/voice-eligibility");
      if (!eligibility.eligible || voiceConversation !== conversationId) {
        voiceStatus.textContent = "Voice is unavailable for this conversation.";
        return;
      }
      document.getElementById("message").value = recognition.results[0][0].transcript;
      voiceStatus.textContent = "Review the transcript and send it through the chat.";
    } catch (error) {
      voiceStatus.textContent = "Could not verify voice eligibility.";
    }
  };
  try {
    recognition.start();
    eligibilityTimer = setInterval(async () => {
      try {
        const state = await load("/api/ops/simulator/" + voiceConversation + "/voice-eligibility");
        if (state.eligible && voiceConversation === conversationId && document.getElementById("consent").checked) return;
      } catch (error) { /* Stop listening if eligibility cannot be verified. */ }
      cleanup();
      recognition.abort();
      voiceStatus.textContent = "Voice is unavailable for this conversation.";
    }, 3000);
  } catch (error) {
    voiceStatus.textContent = "Microphone or speech service unavailable.";
  }
};
