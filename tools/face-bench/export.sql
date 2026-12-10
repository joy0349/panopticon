-- one row per face. No names: people are identified by group id only.
copy (
  select f.id, f."assetId", pv.path, f."imageWidth", f."imageHeight",
         f."boundingBoxX1", f."boundingBoxY1", f."boundingBoxX2", f."boundingBoxY2",
         coalesce(p."personGroupId"::text, '') as person, coalesce((p.name <> '')::int, 0) as named,
         a."localDateTime"::date as day, fs.embedding::text as stored
  from asset_face f
  join asset a on a.id = f."assetId" and a."deletedAt" is null
  join face_search fs on fs."faceId" = f.id
  join lateral (select path from asset_file where "assetId" = a.id and type = 'preview'
                order by "isEdited" limit 1) pv on true
  left join person p on p."personGroupId" = f."personGroupId" and p."ownerId" = a."ownerId"
  where f."deletedAt" is null
  order by f."assetId", f.id
) to stdout with (format csv, header)
