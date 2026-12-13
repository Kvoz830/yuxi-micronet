/*
 * 余息微网数据适配层
 * 将 FastAPI /ws/dashboard 的融合快照映射为前端展示模型。
 */
(function () {
  const ZONE_LETTERS = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H'];
  const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
  const number = (value, fallback = 0) => {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : fallback;
  };

  function normalize(raw) {
    const snapshot = raw || {};
    const sourceZones = Array.isArray(snapshot.zones) ? snapshot.zones : [];
    const sourceNodes = Array.isArray(snapshot.nodes) ? snapshot.nodes : [];
    const localization = snapshot.localization || {};
    const rawPeople = Array.isArray(localization.persons) ? localization.persons : [];
    const rawZoneProbs = localization.zone_probs || {};

    const sortedZones = sourceZones.slice().sort((a, b) => {
      const ga = a.grid || [0, 0, 1, 1];
      const gb = b.grid || [0, 0, 1, 1];
      return (ga[1] - gb[1]) || (ga[0] - gb[0]);
    });
    const maxGridX = Math.max(1, ...sourceZones.map(zone => {
      const grid = zone.grid || [0, 0, 1, 1];
      return number(grid[0]) + number(grid[2]);
    }));
    const maxGridY = Math.max(1, ...sourceZones.map(zone => {
      const grid = zone.grid || [0, 0, 1, 1];
      return number(grid[1]) + number(grid[3]);
    }));

    const personCountByZone = {};
    rawPeople.forEach(person => {
      personCountByZone[person.zone] = (personCountByZone[person.zone] || 0) + 1;
    });

    const zones = sortedZones.map((zone, index) => {
      const key = ZONE_LETTERS[index] || String(index + 1);
      const breathing = number(zone.breathing);
      const heart = number(zone.heart);
      const score = number(zone.score, 100);
      return {
        id: zone.id,
        key,
        name: zone.name || `${key} 区`,
        grid: zone.grid || [0, 0, 1, 1],
        prob: clamp(number(rawZoneProbs[zone.id], zone.prob), 0, 1),
        confidence: clamp(number(zone.confidence), 0, 1),
        count: personCountByZone[zone.id] || 0,
        occupied: Boolean(zone.occupied),
        score,
        level: zone.level || '稳定',
        color: zone.color || '#22a06b',
        reasons: Array.isArray(zone.reasons) ? zone.reasons : [],
        breathing,
        heart,
        motion: number(zone.motion),
        history: {
          breath: (zone.history && Array.isArray(zone.history.breath)) ? zone.history.breath : [],
          heart: (zone.history && Array.isArray(zone.history.heart)) ? zone.history.heart : [],
        },
      };
    });

    const zoneById = Object.fromEntries(zones.map(zone => [zone.id, zone]));
    const zoneIndexByNode = {};
    const normalizedNodes = sourceNodes.map((node, index) => {
      const zone = zoneById[node.zone] || zones[0] || {};
      const grid = zone.grid || [0, 0, 1, 1];
      const localIndex = zoneIndexByNode[node.zone] || 0;
      zoneIndexByNode[node.zone] = localIndex + 1;
      const zoneNodes = sourceNodes.filter(item => item.zone === node.zone).length || 1;
      const offset = (localIndex + 1) / (zoneNodes + 1) - 0.5;
      const centerX = (number(grid[0]) + number(grid[2]) / 2) / maxGridX * 100;
      const centerY = (number(grid[1]) + number(grid[3]) / 2) / maxGridY * 100;
      const confidence = clamp(number(node.confidence), 0, 1);
      return {
        id: index + 1,
        key: node.id,
        name: node.name || node.id,
        zoneId: node.zone,
        zone: zone.key || '',
        zoneName: zone.name || '',
        x: clamp(centerX + offset * 12, 4, 96),
        y: clamp(centerY + offset * 8, 4, 96),
        online: Boolean(node.online),
        presence: Boolean(node.presence),
        breathing_bpm: number(node.breathing),
        heart_rate_bpm: number(node.heart),
        confidence,
        signal_quality: confidence,
        motion_energy: number(node.motion),
        presence_score: number(node.presence_score),
        rssi: number(node.rssi, -100),
        fall_event: Boolean(node.fall_event),
      };
    });

    function sourceNodeForZone(zoneId) {
      return normalizedNodes
        .filter(node => node.zoneId === zoneId)
        .sort((a, b) => b.confidence - a.confidence)[0] || null;
    }

    const people = rawPeople.map((person, index) => {
      const zone = zoneById[person.zone] || zones[0] || {};
      const sourceNode = sourceNodeForZone(person.zone);
      const heart = number(zone.heart);
      const score = number(zone.score, 100);
      return {
        id: index + 1,
        sourceId: person.id || `P${index + 1}`,
        zoneId: person.zone,
        zone: zone.key || '',
        zoneName: zone.name || '',
        source_node: sourceNode ? sourceNode.id : null,
        presence_probability: clamp(number(person.prob), 0, 1),
        breathing_bpm: number(zone.breathing),
        heart_rate_bpm: heart,
        confidence: clamp(number(person.e), 0, 1),
        vitals_source: 'zone',
        status: score < 50 || heart > 110 || (heart > 0 && heart < 50)
          ? 'danger'
          : score < 75 ? 'warn' : 'good',
        level: zone.level || '稳定',
        color: zone.color || '#22a06b',
      };
    });

    const onlineNodes = normalizedNodes.filter(node => node.online).length;
    const maxProbability = zones.reduce((value, zone) => Math.max(value, zone.prob), 0);
    const aiNodes = snapshot.dl && snapshot.dl.nodes ? Object.values(snapshot.dl.nodes) : [];
    const system = {
      source: String(snapshot.source || '--').toUpperCase(),
      updatedAt: snapshot.ts || '--:--:--',
      nodeOnline: onlineNodes,
      nodeTotal: normalizedNodes.length,
      count: number(localization.count),
      countConfidence: clamp(number(localization.count_confidence, maxProbability), 0, 1),
      reliable: localization.reliable !== false,
      calibrating: Boolean(localization.calibrating),
      calibrationProgress: clamp(number(localization.cal_progress), 0, 1),
      note: localization.note || '',
      aiAvailable: Boolean(snapshot.dl && snapshot.dl.available),
      aiModel: snapshot.dl ? snapshot.dl.model || '--' : '--',
      aiActive: aiNodes.filter(node => node && node.active).length,
      aiTotal: normalizedNodes.length,
    };

    const events = (Array.isArray(snapshot.alerts) ? snapshot.alerts : []).map(alert => {
      const zone = zoneById[alert.zone];
      return {
        time: alert.ts || '--:--:--',
        title: alert.text || '状态变化',
        detail: zone ? `${zone.name} · ${zone.level}` : alert.zone || '',
        color: alert.color || '#2f6fed',
      };
    });

    return {
      system,
      nodes: normalizedNodes,
      people,
      zones,
      zoneById,
      events,
      rescueQueue: Array.isArray(snapshot.rescue_queue) ? snapshot.rescue_queue : [],
    };
  }

  function connect({ onSnapshot, onStatus }) {
    let ws = null;
    let reconnectTimer = null;
    let stopped = false;
    let hasSnapshot = false;
    const stateEndpoint = '/api/state';
    const socketEndpoint = '/ws/dashboard';

    const emitStatus = status => {
      if (typeof onStatus === 'function') onStatus(status);
    };

    const loadInitial = async () => {
      try {
        const response = await fetch(stateEndpoint, { cache: 'no-store' });
        if (!response.ok) return;
        const payload = await response.json();
        if (!stopped && payload && Object.keys(payload).length) {
          hasSnapshot = true;
          onSnapshot(payload);
        }
      } catch (error) {
        // WebSocket 仍可独立完成实时数据接入。
      }
    };

    const open = () => {
      if (stopped) return;
      const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
      ws = new WebSocket(`${protocol}://${location.host}${socketEndpoint}`);

      ws.onopen = () => {
        emitStatus({ connected: true });
        if (!hasSnapshot) loadInitial();
      };
      ws.onmessage = event => {
        try {
          const payload = JSON.parse(event.data);
          hasSnapshot = true;
          onSnapshot(payload);
        } catch (error) {
          console.error('Dashboard snapshot parse failed:', error);
        }
      };
      ws.onerror = () => ws.close();
      ws.onclose = () => {
        emitStatus({ connected: false });
        if (!stopped) reconnectTimer = setTimeout(open, 2000);
      };
    };

    loadInitial();
    open();
    return () => {
      stopped = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (ws) ws.close();
    };
  }

  window.RescueDataAdapter = { normalize, connect };
})();
