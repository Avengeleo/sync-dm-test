-- 【STG / PROD】【bi-api / 客服中心】一级菜单「客服中心」+ 角色「客服」（任务 B-1）
-- Archery：实例 app / 库 admin（工单选 admin，勿再写 USE admin）
--
-- DEV 已配置（2026-12-07，通过 BI 菜单管理 / 角色管理接口）：
--   admin_menu：408 客服中心（目录）、409 会话记录、410 客服配置
--   admin_role：314 客服（菜单 408、409）；admin（13）、开发1（305）已追加 408、409、410
--
-- 为什么不写死 ID：各环境 admin_menu、admin_role 的自增 ID 不一致，
--   STG 上曾因直接套用 DEV 的 ID 被占用而出过事故（见 bi-api docs/sql/2026-11-11-stg-user-tag-admin-menu.sql）。
--   这里按 path、role_name 查找，没有再插入，已有则跳过，可重复执行。
--   也不用 SET @变量，Archery 逐条审核时不依赖会话变量。
--
-- 菜单对应的前端页面（bi-web 已有）：
--   客服中心   path=/csCenter          component=Layout
--   会话记录   path=records            component=csCenter/records/index
--   客服配置   path=config             component=csCenter/config/index
--
-- 角色说明：
--   「客服」角色只给「客服中心 → 会话记录」。客服配置接口只认超级管理员（assistant-gateway），不要给客服角色。
--   顶部的客服工作台图标不在菜单里，由服务端决定：账号被超管在「客服配置」里绑定为客服后才显示。
--   admin 角色追加三个菜单后，需要重新登录才能看到（菜单在登录时缓存）。
--   其他需要看到「客服中心」的角色，在 BI 的角色管理里勾选即可。
--
-- 执行后自检：
-- SELECT id,pid,pid_str,menu_name,path,component,menu_type,order_num,status FROM admin_menu
--   WHERE (path='/csCenter' AND pid=0) OR pid=(SELECT id FROM admin_menu WHERE path='/csCenter' AND pid=0 AND deleted_at=0 LIMIT 1);
-- SELECT id,role_name,menu_ids,status FROM admin_role WHERE role_name IN ('客服','admin') AND deleted_at=0;

-- 1) 一级目录：客服中心
INSERT INTO `admin_menu`
(`pid`, `pid_str`, `route_id`, `menu_name`, `path`, `component`, `admin_path`, `icon`, `menu_type`, `status`, `order_num`, `create_by`, `created_at`, `updated_at`, `deleted_at`)
SELECT 0, '0', 0, '客服中心', '/csCenter', 'Layout', '', 'message', 1, 1, 29, 0, UNIX_TIMESTAMP(), UNIX_TIMESTAMP(), 0
FROM DUAL
WHERE NOT EXISTS (
  SELECT 1 FROM `admin_menu` x WHERE x.`path` = '/csCenter' AND x.`pid` = 0 AND x.`deleted_at` = 0
);

-- 2) 二级菜单：会话记录
INSERT INTO `admin_menu`
(`pid`, `pid_str`, `route_id`, `menu_name`, `path`, `component`, `admin_path`, `icon`, `menu_type`, `status`, `order_num`, `create_by`, `created_at`, `updated_at`, `deleted_at`)
SELECT d.`id`, CONCAT('0-', d.`id`), 0, '会话记录', 'records', 'csCenter/records/index', '', 'documentation', 2, 1, 1, 0, UNIX_TIMESTAMP(), UNIX_TIMESTAMP(), 0
FROM `admin_menu` d
WHERE d.`path` = '/csCenter' AND d.`pid` = 0 AND d.`deleted_at` = 0
  AND NOT EXISTS (
    SELECT 1 FROM `admin_menu` c WHERE c.`pid` = d.`id` AND c.`path` = 'records' AND c.`deleted_at` = 0
  )
LIMIT 1;

-- 3) 二级菜单：客服配置
INSERT INTO `admin_menu`
(`pid`, `pid_str`, `route_id`, `menu_name`, `path`, `component`, `admin_path`, `icon`, `menu_type`, `status`, `order_num`, `create_by`, `created_at`, `updated_at`, `deleted_at`)
SELECT d.`id`, CONCAT('0-', d.`id`), 0, '客服配置', 'config', 'csCenter/config/index', '', 'system', 2, 1, 2, 0, UNIX_TIMESTAMP(), UNIX_TIMESTAMP(), 0
FROM `admin_menu` d
WHERE d.`path` = '/csCenter' AND d.`pid` = 0 AND d.`deleted_at` = 0
  AND NOT EXISTS (
    SELECT 1 FROM `admin_menu` c WHERE c.`pid` = d.`id` AND c.`path` = 'config' AND c.`deleted_at` = 0
  )
LIMIT 1;

-- 4) 角色「客服」：客服中心 + 会话记录（DEV 上 menu_id 为空串，menu_ids 为逗号分隔的菜单 ID）
INSERT INTO `admin_role`
(`role_name`, `menu_id`, `menu_ids`, `status`, `role_sort`, `create_by`, `created_at`, `updated_at`, `deleted_at`)
SELECT '客服', '', CONCAT(d.`id`, ',', r.`id`), 1, 20, 0, UNIX_TIMESTAMP(), UNIX_TIMESTAMP(), 0
FROM `admin_menu` d
JOIN `admin_menu` r ON r.`pid` = d.`id` AND r.`path` = 'records' AND r.`deleted_at` = 0
WHERE d.`path` = '/csCenter' AND d.`pid` = 0 AND d.`deleted_at` = 0
  AND NOT EXISTS (
    SELECT 1 FROM `admin_role` x WHERE x.`role_name` = '客服' AND x.`deleted_at` = 0
  )
LIMIT 1;

-- 5) admin 角色追加三个菜单（已包含则不动）
UPDATE `admin_role` ar
JOIN `admin_menu` d ON d.`path` = '/csCenter' AND d.`pid` = 0 AND d.`deleted_at` = 0
JOIN `admin_menu` r ON r.`pid` = d.`id` AND r.`path` = 'records' AND r.`deleted_at` = 0
JOIN `admin_menu` c ON c.`pid` = d.`id` AND c.`path` = 'config' AND c.`deleted_at` = 0
SET ar.`menu_ids` = CONCAT(ar.`menu_ids`, ',', d.`id`, ',', r.`id`, ',', c.`id`),
    ar.`updated_at` = UNIX_TIMESTAMP()
WHERE ar.`role_name` = 'admin' AND ar.`deleted_at` = 0
  AND ar.`menu_ids` IS NOT NULL AND ar.`menu_ids` <> '' AND ar.`menu_ids` <> 'NULL'
  AND FIND_IN_SET(d.`id`, ar.`menu_ids`) = 0;
