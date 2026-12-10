import test from 'node:test';
import assert from 'node:assert/strict';
import {
  canView, costSummary, formatCost, formatMs, formatNumber, formatPercent, tabsForRole,
} from '../../app/admin/static/render.js';

test('only admins get the metrics tab', () => {
  assert.ok(tabsForRole('admin').some((tab) => tab.id === 'metrics' && tab.label === 'Métricas'));
  assert.equal(canView('admin', 'metrics'), true);
  assert.equal(canView('operator', 'metrics'), false);
  assert.equal(canView('end_user', 'metrics'), false);
});

test('missing values are never shown as zero', () => {
  for (const format of [formatMs, formatPercent, formatCost, formatNumber]) {
    assert.equal(format(null), '—');
    assert.equal(format(undefined), '—');
  }
  assert.equal(formatPercent(0), '0 %');
  assert.equal(formatPercent(0.9567), '95,7 %');
  assert.equal(formatMs(0), '0 ms');
  assert.equal(formatCost(0.000012), 'US$ 0,000012');
});

test('cost summary says when prices are missing, invalid or incomplete', () => {
  assert.equal(costSummary({ status: 'not_configured', total: null }), 'No configurado');
  assert.equal(costSummary({ status: 'invalid_configuration', total: null }), 'Configuración de precios inválida');
  assert.equal(costSummary({ status: 'complete', total: 1.5 }), 'US$ 1,50');
  assert.equal(
    costSummary({ status: 'partial', total: 1.5, unpriced_models: ['x', 'y'] }),
    'US$ 1,50 (parcial, sin precio: x, y)',
  );
});
