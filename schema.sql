-- Supabase > SQL Editor ga qo'ying va Run bosing
create table if not exists messages (
  id bigserial primary key,
  msg_id bigint not null unique,
  sender_id bigint,
  sender_name text,
  text text,
  media_type text,
  media_path text,
  created_at timestamptz default now()
);

create table if not exists settings (
  key text primary key,
  value text
);

-- Xavfsizlik: jadvalga faqat service_role orqali kiriladi
alter table messages enable row level security;
alter table settings enable row level security;
