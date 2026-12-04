'use strict';

/**
 * In-memory todo store.
 *
 * Defects (see docs/expanded/spec.md for the requirements):
 *  1. add() accepts a duplicate id and silently REPLACES the earlier item,
 *     and list() returns insertion order instead of newest-first.
 *  2. `settings` is loaded once in the constructor, so a later change to
 *     settings.json has no effect until the process restarts.
 */

const fs = require('fs');
const path = require('path');

const DEFAULT_SETTINGS_PREFIX = path.join(__dirname, '..', 'settings.json');

class Store {
  constructor(settingsPath) {
    this.items = [];
    this.settingsPath = settingsPath || DEFAULT_SETTINGS_PREFIX;
    // BUG(3): read once at startup. The requirement is that `maxItems` is
    // re-read for every request, so an external settings change takes effect
    // without a restart.
    this._settings = this._loadSettings();
  }

  _loadSettings() {
    try {
      return JSON.parse(fs.readFileSync(this.settingsPath, 'utf8'));
    } catch (err) {
      return { maxItems: 100 };
    }
  }

  get maxItems() {
    return this._settings.maxItems;
  }

  /** @returns {{ok: boolean, item?: object, error?: string}} */
  add(id, text) {
    // BUG(1): a duplicate id overwrites the original entry instead of being
    // rejected, so history is lost silently.
    const existing = this.items.find((item) => item.id === id);
    if (existing) {
      existing.text = text;
      return { ok: true, item: existing };
    }
    const item = { id, text };
    this.items.push(item);
    return { ok: true, item };
  }

  /** Newest first, capped at maxItems. */
  list() {
    // BUG(1): returns insertion order; the cap is right but the order is wrong.
    return this.items.slice(this.items.length - this.maxItems);
  }
}

module.exports = { Store };