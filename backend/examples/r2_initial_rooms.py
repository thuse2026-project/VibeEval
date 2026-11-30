"""Assign already prepared R2 invitations to their initial examiners."""

import argparse
import time

from sqlalchemy import select

from app.admin.accounts import load_accounts
from app.db.models import ExaminerRoom, ExamSession, Invitation
from app.db.session import get_session_factory


def assign_initial_rooms(db, assignments, *, apply=False):
    rooms = db.execute(
        select(ExaminerRoom, Invitation)
        .join(Invitation, ExaminerRoom.invitation_hash == Invitation.token_hash)
        .where(ExaminerRoom.room_id.in_(assignments.values()))
        .order_by(ExaminerRoom.room_id)
        .with_for_update(of=(ExaminerRoom, Invitation))
    ).all()
    by_id = {room.room_id: (room, invite) for room, invite in rooms}
    results = []
    for username, room_id in assignments.items():
        if room_id not in by_id:
            raise ValueError(f"找不到房间 {room_id}")
        room, invite = by_id[room_id]
        if (
            room.definition["key"] != "r2-four-stage"
            or len(room.definition["stages"]) != 4
            or invite.expires_at <= int(time.time())
            or db.scalar(
                select(ExamSession.session_id).where(
                    ExamSession.invitation_hash == invite.token_hash
                )
            )
            is not None
        ):
            raise ValueError(
                f"{invite.candidate_name} 必须是有效期内、尚未入场的四题房间"
            )
        results.append((invite.candidate_name, room.creator, username))
        if apply:
            room.creator = username
    return results


def main():
    parser = argparse.ArgumentParser(
        description="为考官指定已建好的初始四题房。默认仅核对，--apply 才写入。"
    )
    parser.add_argument("assignments", nargs="+", metavar="USERNAME=ROOM_ID")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    accounts = load_accounts()
    assignments = {}
    for item in args.assignments:
        username, _, room_id = item.partition("=")
        if (
            username not in accounts
            or username in assignments
            or not room_id.startswith("room_")
            or room_id in assignments.values()
        ):
            parser.error("每个已配置账号须对应一个不同的房间，格式为 USERNAME=ROOM_ID")
        assignments[username] = room_id
    try:
        with get_session_factory().begin() as db:
            changes = assign_initial_rooms(db, assignments, apply=args.apply)
    except ValueError as error:
        parser.error(str(error))
    for candidate, previous, username in changes:
        print(f"{candidate}\t{previous}\t{username}")


if __name__ == "__main__":
    main()
