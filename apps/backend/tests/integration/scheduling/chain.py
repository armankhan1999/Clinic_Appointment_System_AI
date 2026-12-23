"""A synthetic hospital chain for the scheduling tests: four branches in Bengaluru, Orthopaedics at three of
them (one whose slots a HIS masters), Cardiology at the fourth. Every name, place and number is made up.

The clock is fixed on Sunday 16 March 2031, 17:30 in India, so a seven-day search runs Sunday to Saturday and
Monday the 17th is the first day with OPD sessions.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from clinic.compliance.infra.audit_log import SqlAuditWriter
from clinic.db.models import Doctor, DoctorSchedule, Patient
from clinic.integration.infra.models import Connector
from clinic.org.app.fee_master import FeeMaster
from clinic.org.infra.models import Branch, BranchDepartment, Department, DoctorBranch, DoctorDepartment
from clinic.platform.app.entitlements import Entitlements
from clinic.platform.domain.entitlements import EntitlementSnapshot, Feature
from clinic.platform.domain.settings import QUEUE
from clinic.scheduling.api.deps import SchedulingServices, build_scheduling
from clinic.scheduling.contracts import last_completed_visit
from clinic.scheduling.infra.models import HisSlot
from clinic.services.clinic_settings import ClinicSettingsService
from clinic.shared.tenancy import TENANT_1_ID
from tests.unit.test_entitlements import AS_OF, FakeStore, grant

from ..factories import fictional_phone, make_clinic_settings

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2031, 3, 16, 12, 0, tzinfo=UTC)
MONDAY = date(2031, 3, 17)
TUESDAY = MONDAY + timedelta(days=1)
AUDIT_KEY = b"scheduling-test-audit-key-000000"
PEOPLE = ("Asha Verma", "Ravi Shankar", "Neha Kulkarni", "Imran Sheikh")


def at(day: date, hour: int, minute: int = 0) -> datetime:
    """A local time in India as a UTC instant, as the API answers."""
    return datetime.combine(day, time(hour, minute), tzinfo=IST).astimezone(UTC)


@dataclass(frozen=True)
class Chain:
    ortho: uuid.UUID
    cardio: uuid.UUID
    whitefield: uuid.UUID
    koramangala: uuid.UUID
    indiranagar: uuid.UUID  # HIS-mastered
    hebbal: uuid.UUID
    rao: uuid.UUID  # Orthopaedics at Whitefield (Monday) and Koramangala (Tuesday); speaks Kannada
    mehta: uuid.UUID  # Orthopaedics at Koramangala (Monday); speaks Hindi
    iyer: uuid.UUID  # Orthopaedics at Indiranagar, HIS slots
    kumar: uuid.UUID  # Cardiology at Hebbal
    patients: tuple[uuid.UUID, ...]


def _branch(code: str, name: str, lat: str, lon: str, *, his: bool = False) -> Branch:
    return Branch(
        id=uuid.uuid7(),
        code=code,
        name=name,
        kind="hospital",
        address=f"1 {name} Main Road",
        city="Bengaluru",
        state_code="KA",
        pincode="560001",
        phone="+12025550100",
        timezone="Asia/Kolkata",
        status="active",
        slot_master="his" if his else "slotsense",
        latitude=Decimal(lat),
        longitude=Decimal(lon),
    )


def _session(
    doctor: uuid.UUID, branch: uuid.UUID, dept: uuid.UUID, weekday: int, hour: int
) -> DoctorSchedule:
    return DoctorSchedule(
        doctor_id=doctor,
        branch_id=branch,
        department_id=dept,
        weekday=weekday,
        start_time=time(hour),
        end_time=time(hour + 1),
        slot_minutes=30,
    )


async def build_chain(
    session_factory: async_sessionmaker[AsyncSession], *, his_synced_minutes_ago: int = 60, patients: int = 2
) -> Chain:
    """One transaction per table kind, so the remote database is asked only a few times."""
    wf = _branch("whitefield", "Whitefield", "12.969800", "77.750000")
    kor = _branch("koramangala", "Koramangala", "12.935200", "77.624500")
    ind = _branch("indiranagar", "Indiranagar", "12.978400", "77.640800", his=True)
    heb = _branch("hebbal", "Hebbal", "13.035800", "77.597000")
    ortho = Department(id=uuid.uuid7(), code="ortho", name="Orthopaedics", specialty_code="orthopaedics")
    cardio = Department(id=uuid.uuid7(), code="cardio", name="Cardiology", specialty_code="cardiology")
    rao = Doctor(id=uuid.uuid7(), name="Dr. Kavya Rao", specialty="Orthopaedics", languages=["en", "kn"])
    mehta = Doctor(id=uuid.uuid7(), name="Dr. Arjun Mehta", specialty="Orthopaedics", languages=["hi", "en"])
    iyer = Doctor(id=uuid.uuid7(), name="Dr. Meera Iyer", specialty="Orthopaedics", languages=["en"])
    kumar = Doctor(id=uuid.uuid7(), name="Dr. Ravi Kumar", specialty="Cardiology", languages=["en"])
    people = [
        Patient(
            id=uuid.uuid7(),
            phone=fictional_phone(),
            full_name=name,
            consent_at=NOW,
            consent_source="staff_verbal",
            registered_via="staff",
        )
        for name in PEOPLE[:patients]
    ]
    async with session_factory() as session:
        await make_clinic_settings(session)
        session.add_all([wf, kor, ind, heb, ortho, cardio, rao, mehta, iyer, kumar, *people])
        await session.flush()
        session.add_all(
            [BranchDepartment(branch_id=b.id, department_id=ortho.id) for b in (wf, kor, ind)]
            + [BranchDepartment(branch_id=heb.id, department_id=cardio.id)]
            + [
                DoctorBranch(doctor_id=d.id, branch_id=b.id)
                for d, b in ((rao, wf), (rao, kor), (mehta, kor), (iyer, ind), (kumar, heb))
            ]
            + [
                DoctorDepartment(doctor_id=d.id, department_id=dept.id, is_primary=True)
                for d, dept in ((rao, ortho), (mehta, ortho), (iyer, ortho), (kumar, cardio))
            ]
        )
        # Indiranagar's slots come from its hospital system; his_slots names its connector (revision 0026).
        his = Connector(
            connector_type_code="hl7_v2",
            adapter_version="1.0.0",
            name="Indiranagar HIS",
            environment="sandbox",
        )
        session.add(his)
        await session.flush()
        session.add_all(
            [
                _session(rao.id, wf.id, ortho.id, 0, 9),
                _session(rao.id, kor.id, ortho.id, 1, 9),
                _session(mehta.id, kor.id, ortho.id, 0, 9),
                _session(kumar.id, heb.id, cardio.id, 0, 8),
                HisSlot(
                    connector_id=his.id,
                    branch_id=ind.id,
                    doctor_id=iyer.id,
                    start_time=at(MONDAY, 8),
                    end_time=at(MONDAY, 8, 20),
                    synced_at=datetime.now(UTC) - timedelta(minutes=his_synced_minutes_ago),
                ),
            ]
        )
        await session.commit()
    return Chain(
        ortho=ortho.id,
        cardio=cardio.id,
        whitefield=wf.id,
        koramangala=kor.id,
        indiranagar=ind.id,
        hebbal=heb.id,
        rao=rao.id,
        mehta=mehta.id,
        iyer=iyer.id,
        kumar=kumar.id,
        patients=tuple(p.id for p in people),
    )


def queue_plan(*, on: bool = True) -> Entitlements:
    """Tenant 1's plan with the OPD queue (F13) switched on or off."""
    feature = Feature(name="OPD queue", kind="switch", in_every_plan=False, lowest_limit=0)
    plan = EntitlementSnapshot(as_of=AS_OF, features={QUEUE: feature}, grants={QUEUE: (grant(enabled=on),)})
    return Entitlements(FakeStore({TENANT_1_ID: plan}))


def scheduling(session_factory: async_sessionmaker[AsyncSession]) -> SchedulingServices:
    """The services as the app builds them, on the fixed clock."""
    return build_scheduling(
        session_factory,
        ClinicSettingsService(session_factory),
        FeeMaster(last_visit=last_completed_visit),
        SqlAuditWriter(AUDIT_KEY),
        entitlements=queue_plan(),
        clock=lambda: NOW,
    )
