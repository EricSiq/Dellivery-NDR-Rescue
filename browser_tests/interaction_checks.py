"""Deterministic delayed-response checks for real console event handlers.

API functions are temporarily stubbed; no shipment writes or model calls occur.
Run through browser_tests.smoke so the actual application assets are tested.
"""


def check_interactions(page):
    results = page.evaluate("""async () => {
      const originals = {post, load, refreshAndReselect};
      const results = [];
      const event = {preventDefault() {}};
      const start = document.getElementById('start');
      const send = document.getElementById('send');
      const chat = document.getElementById('chat');
      const input = document.getElementById('message');
      const awb = document.getElementById('awb');
      const deferred = () => {
        let resolve;
        const promise = new Promise(done => {resolve = done;});
        return {promise, resolve};
      };
      async function test(name, run) {
        document.getElementById('sign-out').click();
        authorization = 'synthetic-interaction-test';
        load = async () => ({messages: []});
        refreshAndReselect = async () => [];
        try { await run(); results.push({case: name, passed: true}); }
        catch (error) { results.push({case: name, passed: false, error: error.message}); }
      }
      try {
        await test('duplicate_customer_submit', async () => {
          const response = deferred();
          let requests = 0;
          post = () => {requests++; return response.promise;};
          conversationId = 'thread-a'; input.value = 'Deliver tomorrow morning';
          const first = send.onsubmit(event);
          const second = send.onsubmit(event);
          response.resolve({messages: [{text: 'Synthetic response'}], inspector: {}});
          await Promise.all([first, second]);
          if (requests !== 1) throw new Error('One submission produced ' + requests + ' requests');
        });
        await test('old_turn_cannot_enter_new_chat_or_clear_draft', async () => {
          const response = deferred();
          post = path => path.endsWith('/start')
            ? Promise.resolve({conversation_id: 'thread-b', messages: [{text: 'Opening B'}]})
            : response.promise;
          conversationId = 'thread-a'; input.value = 'Message A';
          const pending = send.onsubmit(event);
          awb.value = 'TENANT-B'; await start.onsubmit(event);
          input.value = 'Draft for B';
          response.resolve({messages: [{text: 'Reply for A'}], inspector: {}});
          await pending;
          if (chat.textContent.includes('Reply for A') || input.value !== 'Draft for B')
            throw new Error('Old response contaminated the new chat or erased its draft');
        });
        await test('opening_uses_requested_awb', async () => {
          const response = deferred(); post = () => response.promise;
          awb.value = 'TENANT-A'; const pending = start.onsubmit(event);
          awb.value = 'TENANT-B';
          response.resolve({conversation_id: 'thread-a', messages: [{text: 'Opening A'}]});
          await pending;
          if (simAwb !== 'TENANT-A') throw new Error('Opening labelled with an AWB that was never requested');
        });
        await test('duplicate_start', async () => {
          const response = deferred(); let requests = 0;
          post = () => {requests++; return response.promise;};
          awb.value = 'TENANT-A';
          const first = start.onsubmit(event); const second = start.onsubmit(event);
          response.resolve({conversation_id: 'thread-a', messages: []});
          await Promise.all([first, second]);
          if (requests !== 1) throw new Error('Double start created ' + requests + ' requests');
        });
        await test('old_operator_poll_cannot_enter_new_chat', async () => {
          const response = deferred(); load = () => response.promise;
          post = async () => ({conversation_id: 'thread-b', messages: [{text: 'Opening B'}]});
          conversationId = 'thread-a';
          const pending = document.getElementById('operator-refresh').onclick();
          awb.value = 'TENANT-B'; await start.onsubmit(event);
          response.resolve({messages: [{text: 'Operator for A'}]}); await pending;
          if (chat.textContent.includes('Operator for A') || seenOperatorReplies !== 0)
            throw new Error('Operator poll crossed conversation boundaries');
        });
        await test('inspector_refresh_preserves_unsent_operator_draft', async () => {
          load = async () => [];
          const row = {id: 'draft-thread', awb: 'TENANT-DRAFT', state: 'HUMAN_TAKEOVER', events: []};
          renderInspector(row);
          const reply = document.querySelector('input[placeholder="Operator reply"]');
          reply.value = 'Unsent operator reply'; reply.dispatchEvent(new Event('input'));
          reply.focus(); reply.setSelectionRange(5, 5);
          renderInspector(row);
          const refreshed = document.querySelector('input[placeholder="Operator reply"]');
          if (refreshed.value !== 'Unsent operator reply'
              || document.activeElement !== refreshed || refreshed.selectionStart !== 5)
            throw new Error('Inspector refresh lost an unfinished operator response');
        });
        await test('operator_ack_preserves_newer_draft', async () => {
          load = async () => [];
          const response = deferred(); post = () => response.promise;
          const row = {id: 'reply-thread', awb: 'TENANT-REPLY', state: 'HUMAN_TAKEOVER', events: []};
          renderInspector(row);
          const reply = document.querySelector('input[placeholder="Operator reply"]');
          reply.value = 'Submitted reply'; reply.dispatchEvent(new Event('input'));
          const pending = reply.form.onsubmit(event);
          reply.value = 'Next draft'; reply.dispatchEvent(new Event('input'));
          renderInspector(row);
          response.resolve({messages: []}); await pending;
          if (document.querySelector('input[placeholder="Operator reply"]').value !== 'Next draft')
            throw new Error('Acknowledgment erased a newer operator draft');
        });
      } finally {
        document.getElementById('sign-out').click();
        post = originals.post; load = originals.load;
        refreshAndReselect = originals.refreshAndReselect;
      }
      return results;
    }""")
    failed = [row for row in results if not row["passed"]]
    assert not failed, f"Interaction regressions: {failed}"
    return results
