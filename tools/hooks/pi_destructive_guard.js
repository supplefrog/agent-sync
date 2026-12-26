'use strict';

const { reason } = require('./destructive_guard.js');

module.exports = function guard(pi) {
  // Nested codemode calls also arrive here with parentToolCallId.
  pi.on('tool_call', (event, ctx) => {
    try {
      if (event.toolName !== 'powershell' && event.toolName !== 'bash') return;
      const why = reason(event.input.command, ctx.cwd);
      if (why) return { block: true, reason: why };
    } catch {
      // Pi treats an uncaught tool_call exception as a denial.
    }
  });
};
