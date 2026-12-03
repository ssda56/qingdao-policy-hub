-- Run once as admin on Hong Kong MySQL 8.4 LTS (2C8G, UTC+08:00)
CREATE DATABASE IF NOT EXISTS qingdao_policy_prod
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE DATABASE IF NOT EXISTS qingdao_policy_dev
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE DATABASE IF NOT EXISTS qingdao_policy_test
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;

-- Replace passwords with strong random strings before executing:
-- CREATE USER 'qingdao_prod_app'@'%' IDENTIFIED BY 'REPLACE_PROD_PASSWORD';
-- GRANT SELECT, INSERT, UPDATE, DELETE ON qingdao_policy_prod.* TO 'qingdao_prod_app'@'%';
--
-- CREATE USER 'qingdao_dev_app'@'%' IDENTIFIED BY 'REPLACE_DEV_PASSWORD';
-- GRANT ALL PRIVILEGES ON qingdao_policy_dev.* TO 'qingdao_dev_app'@'%';
-- GRANT ALL PRIVILEGES ON qingdao_policy_test.* TO 'qingdao_dev_app'@'%';
-- FLUSH PRIVILEGES;
