"""封禁检测的账号详情组装，复用共享客户端和缓存。"""
import asyncio


async def get_player_details(clients, index, player):
    count = len(clients)
    account_id = player["id"]
    clan_id = player["attributes"].get("clanId", "")
    clan, survival, (tier, point), latest = await asyncio.gather(
        clients[index % count].get_clan_name(clan_id),
        clients[(index + 1) % count].get_player_survival_level(account_id),
        clients[(index + 2) % count].get_player_ranked_info(account_id),
        clients[(index + 3) % count].get_player_latest_match_info(account_id, player),
    )
    return {"clan_name": clan, "survival_level": survival,
            "rank_tier": tier, "rank_point": point, "latest_match": latest}
