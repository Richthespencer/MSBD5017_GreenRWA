import { network } from "hardhat";

const { ethers } = await network.create();

async function main() {
  const [admin, oracle1, oracle2, oracle3, investorA, investorB] = await ethers.getSigners();

  const MAX_STALENESS = 86400; // 24 hours
  const MAX_TOLERANCE_BPS = 500; // 5.00%
  const BASE_DIVIDEND = ethers.parseEther("10.0");

  console.log("Deploying MultiOracleHub...");
  const OracleHub = await ethers.getContractFactory("MultiOracleHub");
  const oracleHub = await OracleHub.deploy(
    [oracle1.address, oracle2.address, oracle3.address],
    2,
    MAX_STALENESS,
    MAX_TOLERANCE_BPS
  );
  await oracleHub.waitForDeployment();
  const hubAddr = await oracleHub.getAddress();
  console.log("MultiOracleHub deployed to:", hubAddr);

  console.log("Deploying TokenizedRWAPool...");
  const RWAPool = await ethers.getContractFactory("TokenizedRWAPool");
  const rwaPool = await RWAPool.deploy(hubAddr, BASE_DIVIDEND, {
    value: ethers.parseEther("20.0"),
  });
  await rwaPool.waitForDeployment();
  const poolAddr = await rwaPool.getAddress();
  console.log("TokenizedRWAPool deployed to:", poolAddr);

  await rwaPool.assignShares(investorA.address, 600);
  await rwaPool.assignShares(investorB.address, 400);
  console.log("Assigned 60%/40% pool shares to Investor A and Investor B.");
  console.log("Deployment complete (admin:", admin.address, ")");
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
