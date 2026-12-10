-- replaces face embeddings in place; faces, boxes and people are not touched
\set ON_ERROR_STOP on
begin;
create temporary table new_embedding (id uuid primary key, embedding text not null) on commit drop;
\copy new_embedding from '/tmp/face-swap/new.csv' with (format csv)
lock table face_search in exclusive mode;
do $$
declare have int; want int; hit int;
begin
  select count(*) into have from face_search;
  select count(*) into want from new_embedding;
  select count(*) into hit from face_search f join new_embedding n on n.id = f."faceId";
  if have <> want or hit <> have then
    raise exception 'face set changed: % stored, % new, % matching', have, want, hit;
  end if;
end $$;
update face_search f set embedding = n.embedding::vector from new_embedding n where n.id = f."faceId";
insert into system_metadata (key, value) values ('system-config', '{}') on conflict (key) do nothing;
update system_metadata set value = jsonb_set(
    value, '{machineLearning}',
    coalesce(value->'machineLearning', '{}') || jsonb_build_object(
      'facialRecognition',
      coalesce(value->'machineLearning'->'facialRecognition', '{}') || '{"modelName": "antelopev2"}'))
  where key = 'system-config';
commit;
