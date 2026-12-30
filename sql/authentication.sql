-- Idempotent migration for existing databases; users remain the source of password hashes.
create table if not exists modweave.auth_accounts (
    username varchar(50) primary key references modweave.users(username) on delete cascade,
    password_changed_at timestamp with time zone default current_timestamp not null,
    token_version bigint default 0 not null
);
create table if not exists modweave.auth_challenges (
    id uuid primary key,
    username varchar(50) not null references modweave.users(username) on delete cascade,
    purpose varchar(20) not null check (purpose in ('LOGIN', 'RECOVERY')),
    code_hash varchar(255) not null,
    expires_at timestamp with time zone not null,
    attempts integer default 0 not null
);
-- Retain the version of already revoked sessions; remove account-wide lockout state.
alter table modweave.auth_accounts drop column if exists locked;
alter table modweave.auth_accounts drop column if exists failed_attempts;
-- A public recovery request must never cancel another person's outstanding code.
alter table modweave.auth_challenges drop constraint if exists auth_challenges_username_purpose_key;
create index if not exists auth_challenges_expiry_idx on modweave.auth_challenges(expires_at);
create index if not exists auth_challenges_account_idx on modweave.auth_challenges(username, purpose);

create table if not exists modweave.auth_protection_counters (
    counter_key varchar(64) primary key,
    value integer not null check (value >= 0),
    expires_at timestamp with time zone not null
);
create index if not exists auth_protection_expiry_idx on modweave.auth_protection_counters(expires_at);

create table if not exists modweave.auth_captchas (
    id uuid primary key,
    answer_hash varchar(64) not null,
    binding_hash varchar(64) not null,
    expires_at timestamp with time zone not null
);
create index if not exists auth_captchas_expiry_idx on modweave.auth_captchas(expires_at);

-- Use the actual password-creation time for new users, independent of the JVM timezone.
create or replace function modweave.initialize_auth_account() returns trigger
language plpgsql as $$
begin
    insert into modweave.auth_accounts(username, password_changed_at)
    values (new.username, current_timestamp)
    on conflict (username) do nothing;
    return new;
end;
$$;
drop trigger if exists users_initialize_auth_account on modweave.users;
create trigger users_initialize_auth_account after insert on modweave.users
for each row execute function modweave.initialize_auth_account();
