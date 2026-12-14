(function (root) {
  'use strict';
  const supported = Object.freeze({
    aha_bls_provider_manual_ebook: 'Manual',
    aha_heartsaver_first_aid_in_person: 'First Aid',
    aha_heartsaver_first_aid_online: 'First Aid'
  });
  function inspect(courseId, addons, active) {
    if (!Array.isArray(addons)) return [];
    const counts = new Map();
    for (const item of addons) if (typeof item?.key === 'string') counts.set(item.key, (counts.get(item.key) || 0) + 1);
    return addons.map(item => {
      const key = typeof item?.key === 'string' ? item.key : '';
      const price = item?.unit_amount;
      const group = String(courseId) === '209806' && Object.hasOwn(supported, key) ? supported[key] : null;
      const state = !key || counts.get(key) !== 1 || !Number.isSafeInteger(price) || price < 0
        ? 'Needs review' : active !== true || item.active !== true ? 'Disabled'
          : !group ? 'Not shown by checkout' : 'Shown at checkout';
      return {key, group, price, state, label: typeof item?.display_name === 'string' ? item.display_name : key || 'Unnamed add-on'};
    });
  }
  const api = Object.freeze({inspect});
  if (typeof module !== 'undefined') module.exports = api;
  else root.LanderWareCourseAddons = api;
})(globalThis);
